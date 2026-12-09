# December desktop integration

This update records an earlier implementation pass across the APRIL/ChatGPT
comparison. The changes are connected to the ordinary task runner, native UI,
saved evidence and existing permissions. They do not establish identical model
answers or provision a hosted service. The displayed release stays 2.8.0 until
the wider release acceptance is completed.

See [10 December follow-through](DECEMBER_10_IMPLEMENTATION.md) for the subsequent
updates. In particular, automatic date charts now use elapsed-time spacing,
research receipts support full-text search and exact pagination, and optional
real-time semantic/manual turn controls extend the voice workflow described here.

## What changed

| Comparison area | Implemented behavior | How to use or verify it |
| --- | --- | --- |
| Response orchestration | A task preview quotes requested outcomes and constraints, shows routes from locally known tool selections, and identifies unavailable coding routes. Identical failed read calls stop being executed after two failures in a segment; a different query or new user follow-up can make progress. | Turn options → Preview task choices. Check the full request when the bounded checklist reports truncation. Tool receipts distinguish a suppressed read from a new attempt. |
| Rich responses | The data-only `april-data` format selects a conservative chart or table and retains an inspectable complete table. Chart/table switching is trusted app code. Missing values and numeric-looking text are never silently coerced; chart limits fall back to a table. | Request a chart and inspect the Complete table view. Automatic dates use equally spaced observations, not an elapsed-time axis. |
| Memory | Prepare exact-source consolidation or select a correction to keep. The native review binds every selected memory revision and original source snapshot; stale sources invalidate approval. Expiration is not extended. | Select memories in Memory, prepare a consolidation/correction preview, inspect provenance and approve the exact wording. This does not infer new personal facts. |
| Voice and tasks | A completed user caption can be reviewed into an ordinary selected-tool task while the same real-time audio session remains active. An explicitly reviewed status or result can then be shared into that same session. | In the live voice panel choose Review task and keep talking. Run the prepared task using ordinary turn controls. Review and share its recorded status/result. Local TTS does not compete with live audio. |
| Work completion | `work.review` reads plan acceptance conditions, real tool receipts, failed attempts and uncertain actions. Activity shows an outcome review after every run. A completed response is never treated as owner acceptance. | Use work/research/code mode for the model tool; open Activity for the saved outcome review. Failed attempts may have been recovered and are labeled accordingly. |
| Responsibilities | Review baselines compare meaningful saved evidence and expose before/after changes. Monitor ticks and run identifiers alone no longer create false change alerts. Attention summaries distinguish due, changed, blocked and otherwise reviewable work. | Open Responsibilities, review a baseline, run an explicitly configured read-only check and inspect the changes. |
| Native computer use | Fresh-token control discovery supports bounded search, pagination and ambiguity. Granted-app discovery does not switch permissions. Recovery preserves uncertain-action receipts and obtains fresh observations without replay. | Select native apps through the existing permission flow, then use Desktop tools. Inspect an uncertain action before any further change. |
| Browser workflows | A bounded text observation waits on the same selected page/frame and returns fresh control evidence. Navigation, account or handoff changes invalidate the observation. | `browser.wait_for_text` observes for at most eight seconds; timeout does not imply the action failed or authorize replay. |
| Research | `research_evidence.catalog` and `assess` bind claim attributions to exact passages in allowed current-run read receipts. Supporting and contrary attributions, discovery-only coverage and missing evidence remain visible. | Use research/work/code mode. Read originals through selected tools, obtain the catalog, then audit important claims. The research viewer inspects saved audit receipts. |
| Plugin discovery | A local searchable catalog offers bundled research, spreadsheet, code review, writing, meeting and project templates with truthful local connection readiness. Existing exact native review handles installation. | Plugin packages → Discover workflows. Inspect/edit the manifest, review and install, then select its skill and tools for the message. |
| Space editing | Workbooks support separate literal-value pivot summary sheets and range number formats. Markdown pages support exact selected-passage replacement with UTF-16-safe offsets. Transforms return drafts for review; persistence uses existing revision checks. | Space → workbook pivot/format controls or page selection replacement. Inspect preview and save the revision. Original sheets and source history are retained. |
| Shopping and maps | Product cards support local query/currency/budget filtering, price ordering and deliberate selected-item comparison. Existing explicit external map/route handoffs remain available. | Filter a supplied product card, select products and compare. Budgets never convert currencies; missing prices remain unknown. Maps and product cards do not supply live inventory or route calculation. |
| Coding coordination | A dependency task starts as soon as its successful prerequisite ends; unrelated slow repositories no longer create a whole-wave barrier. Same-repository work remains serialized. Structured command exit/diff observations accompany every task. | Select separately granted Coding projects and run a bounded task graph. Inspect actual command receipts; a zero exit alone does not establish test coverage. |
| Performance | Each actual task segment records elapsed time, first visible output, model rounds, tool time/count, cache hits, suppressed repeated failures and parallel-read batches. Measurements contain no prompts, source paths or result text. | Activity → Outcome review. First output may be progress text, and summed concurrent tool durations differ from wall time. No ChatGPT speed claim is inferred. |
| Quality acceptance | Matched captured cases expose missing evidence, incomplete/stale human scoring, failed mechanical checks and reviewer verdicts. Elapsed times are compared only for matching recorded setup and complete captured answers. | Response checks → import/run actual captures, review each rubric and inspect matched case review. A reviewed case pair is not product-wide parity. |

## Evidence and behavior boundaries

Research quote matching proves that the supplied passage occurred in a saved
receipt. It does not prove entailment, factual correctness, source independence
or the publication date. Search snippets and URL-only annotations are explicitly
different from retrieved original text. Generated answers, artifact contents,
unknown tool namespaces and state-changing receipts cannot become independent
source passages.

Memory consolidation uses saved wording and an owner-selected keeper. It is
deliberately conservative: conflicting values under the same normalized key
require a selected correction or manually reviewed wording. One-use review
tickets expire, account/source changes invalidate them, and old revisions remain
available. Reviewing a statement does not independently verify its truth.

Voice task execution uses the normal task runner and existing tool selections.
The audio service does not acquire an unrestricted new function-call surface.
Sharing a status/result requires reviewing the exact bounded payload, and late
callbacks cannot submit it to another owner/session. Partial work remains
partial. Existing end-and-handoff behavior is retained.

Space pivots aggregate literal typed values into a separate snapshot sheet.
Formula group keys are excluded and reported; formulas and missing/non-numeric
measurements are not evaluated or imputed. Number formats preserve literal
types and skip formula cells. These controls are not a general Excel pivot
engine or full-fidelity arbitrary Office round-trip editor.

## Services and acceptance still required

The existing source already contains many optional service adapters. This
commit does not create a shared account backend, publicly shared Space,
multi-user co-editing, hosted coding/computer sessions, always-on cloud workers,
licensed live maps/inventory feeds or a public executable plugin marketplace.
Those need concrete infrastructure, service credentials and product choices.
Normal ChatGPT sign-in does not supply separate image or real-time audio API
credentials. Existing optional connections remain explicit.

Run `./verify.sh` and inspect the exact commit's five GitHub Actions jobs:
offline/UI tests, isolated preview, isolated analytics, Apple Silicon build and
Intel build. Browser interaction checks require an installed runnable Chromium;
a skip is not a passing browser observation. Microphone quality, live audio,
macOS Accessibility behavior, provider grants and actual model response quality
still require the corresponding checks in `ON_MAC_ACCEPTANCE.md`.

Use the existing 100-case evaluation catalog for real matched captures with the
same prompt, recorded settings and, for manual cases, source/environment digest.
No synthetic model answers, passing live sessions or parity percentages are
created by this implementation.
