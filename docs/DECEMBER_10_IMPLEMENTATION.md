# 10 December 2026 implementation follow-through

This change builds on `fa2cff4` on `main`. The comparison included several
features already implemented in that revision: concurrent reviewed voice tasks,
multi-repository coding, isolated Python analytics, source-backed memory
consolidation, research claim audits, Space editors and read-only remote work.
Those features remain in place. This pass closes concrete gaps in their current
behavior and adds a daily briefing flow. The displayed release remains 2.8.0;
source changes do not establish identical responses or hosted ChatGPT access.

## Implemented in this pass

| Area | New behavior | Entry point |
| --- | --- | --- |
| Semantic recall | The latest request and bounded query facets participate in live and indexed similarity. Historical prefix text no longer consumes the entire query budget. Coverage is inspectable and native model/language spaces remain isolated. | Memory and Composer/context previews |
| Research evidence | Search saved receipt text, read exact hash-bound passages by offset, inspect source URL repetition and reported date metadata. Evidence beyond the initial catalog excerpt becomes reachable without adding provider access. | Existing `research_evidence` tools and saved research audit view |
| Personalization | An optional account default pins a saved assistant revision. Ordinary composer selection can override it for one message. Editing or deleting the profile clears its default; background work receives no new tools or implicit assistant selection. | Assistants |
| Daily briefing | Choose a focus, timezone and local metadata categories. Preview prioritized blockers, reviews, reminders and ongoing work. Place a source-bound draft in chat or explicitly schedule fresh read-only briefings every 24 hours. | Daily briefing and Capability directory |
| Real-time voice | Balanced pause detection, patient semantic turn detection and manual turn submission. Manual submission actually commits the collected audio and requests a response; empty/short input, pending responses and stale sessions are guarded. Session first-audio observations describe actual events. | Real-time voice settings and active session controls |
| Browser dialogs | Pending ordinary JavaScript dialogs are visible evidence, with a separate one-use native review for a decision. The initiating browser action remains uncertain. Sensitive prompts, stale dialogs and unapproved frames require owner handoff. | Existing selected Browser tools |
| Coding repair | Matching failed-command signatures and source-bound repair history are visible. Each exact failure receipt can start one reviewed repair, with at most three starts per unchanged source. Unconfirmed starts remain consumed and link to their saved conversation. | Coding workspace → Investigate recorded failures |
| Workbook formulas | A bounded evaluator supports conditional/comparison expressions, typed text/logical values, lazy branches, conditional aggregates, exact lookup and selected text/rounding operations. Structural and unsupported-expression errors remain explicit. | Space workbook preview and export |
| Workbook editing | Paste a bounded rectangular range as a reviewable draft; preserve typed cells and explicit formulas. Saving uses the existing revision checks. | Space workbook editor |
| Slide editing | Align, distribute, resize to match and reorder selected custom-position slide elements as editable drafts. | Space slide editor |
| Charts | Numeric coordinates and ISO-date intervals determine proportional line-chart spacing. Original labels, data and coordinates remain inspectable. Invalid/mixed dates use the disclosed fallback. | Data/chart blocks and complete table/CSV views |

Focused details are in [research and memory](research_memory_updates.md),
[voice turn controls](voice_turn_controls.md),
[browser dialogs](browser_dialogs.md), and
[artifact editing](artifact_editor_updates.md). See also
[coding repair history](coding_repair_updates.md).

## Daily briefings

Briefing preferences are local and account scoped. The four source categories
are work items, due reminders, active responsibilities and schedules. The preview
reads bounded metadata such as titles, status, dates and dependency counts;
it does not read stored email, messages, arbitrary files or provider tokens.
Reminders cover the next 24 hours. The preview reports how many matching items
were shown and whether its item cap omitted some records.

**Draft in chat** rechecks the current preferences and evidence digest, then
places the prepared prompt in the composer. It neither sends the prompt nor
starts another task. Existing composer text is preserved. Choose the ordinary
model and tools before submitting it.

**Review and schedule** requires saved preferences, a model, the first run time,
and explicit read-only app/web choices. The native confirmation includes the
exact profile and schedule. Its category selection includes new records added
later, so each run reads current metadata rather than repeatedly summarizing an
old snapshot. Briefing schedules exclude themselves from scheduled-source
metadata to avoid self-generated status loops.

The schedule binds the profile revision and its model/app/web scope. Editing
preferences pauses existing briefing schedules. A running job revalidates its
scope before model/token/tool boundaries and before completion. It cannot keep
running under silently changed preferences. Interrupted jobs retain the existing
no-replay behavior. Only one active briefing schedule is allowed per account;
pause or remove an old schedule before creating a replacement.

This uses the existing local scheduler: an awake, connected, signed-in Mac is
required. Closing the window requires the independently enabled background
agent. The interval is 24 elapsed hours, not a timezone-aware wall-clock rule;
daylight-saving transitions can shift the local delivery time. The chosen IANA
timezone controls briefing dates. The optional remote worker is a separate
service and does not silently receive local categories or credentials.

## Disposition of the broader comparison

| Comparison topic | Current disposition |
| --- | --- |
| Better answers, language quality, intelligent tool choice | Current request/continuity handling and retrieval are improved. Actual answer quality comes from the selected model and needs matched captures and human review. Code cannot substantiate an unmeasured ChatGPT parity percentage. |
| Persistent personal agent and long goals | Saved assistants, the new explicit default, responsibilities, dependency work, daily briefings and read-only recurring checks are implemented. They keep existing owner review and selected scopes. |
| Broader apps and workflows | Existing built-in adapters, scoped multi-app reads, reviewed writes, MCP/OAuth and bundled plugin templates remain available. Daily briefings can combine their explicitly selected read tools. New service registrations and credentials require real setup. |
| Coding agents | Existing restricted Codex execution, repository retrieval, reviewed failure repair, source-bound acceptance and independent multi-repository dependency tasks remain available. New repair-start receipts and per-source limits prevent blind repeats through the repair workflow. Dependency installation, unsupported runtimes and hosting are not silently granted. |
| Rich results and Office editing | Formula coverage, bulk grid editing, slide arrangement and proportional charts improve this pass. Arbitrary Excel functions, Office round-trip fidelity and visual design quality still require format-specific work and target-app review. |
| Browser and desktop | Fresh evidence, reviewed dialogs, native handoff and current-scope controls are implemented. Login prompts/password-manager integration and live macOS Accessibility behavior require actual account/device acceptance. |
| Always-on hosted agent/browser/coding, shared accounts, co-editing, public links | These are separate infrastructure products. The repository's optional read-only worker is available, but this change provisions no services, billing, domains, credentials or shared storage. |
| Dedicated email task address | No mail receiver/domain is configured. Existing selected Gmail reads and the remote worker's authenticated fixed event triggers do not constitute an inbound email service. |
| Real-time maps, inventory and wider licensed feeds | Existing explicit adapters require configured providers and their coverage. Coordinate diagrams and search cards do not become route computation, product inventory or licensed feed access. |
| Voice quality and speed | New turn controls and measured session events are implemented. Microphone behavior, speech quality, live provider timing and continuous visual understanding are not proved by offline tests. |

## Verification and acceptance

The new regression suites cover account isolation, stale revisions, exact scopes,
atomic scheduling, fresh source capture, mid-run preference invalidation, manual
audio submission, dialog uncertainty, receipt pagination, formula semantics,
editable exports and numeric/date chart geometry. Browser interaction fixtures
exercise the real composed UI when a runnable Chromium is available; a skipped
browser check is not a successful UI observation.

Run `./verify.sh` and inspect this exact commit's GitHub Actions jobs: required
offline/UI tests, isolated preview, isolated analytics and Intel/Apple Silicon
builds. The existing `ON_MAC_ACCEPTANCE.md` and 100-case `evals` catalog cover
live device/provider and response-quality review. No fixtures here manufacture
successful live model answers, token access, deployed services or product-wide
quality measurements.

All new database structures are additive. This pass does not overwrite saved
chats, change the archived branch or grant tool access through an assistant,
briefing preview, plugin instruction or imported source.
