# Integrated desktop capability update

This update connects several previously separate desktop workflows. It adds real
isolated Python computation, separately granted repository agents, passage-level
memory indexing, reviewed voice-to-task handoff, recurring responsibility checks,
fresh browser recovery, and dependency-aware workbook calculations. These are
source changes on the existing macOS application; they do not create a managed
cloud service or change the signed-in account's OpenAI entitlements.

## Python analysis

Use **Python analysis** in the workspace navigation. Open datasets with the
existing native dataset picker, select the snapshots to import, and start a
session for the current conversation. Starting a session displays the dataset
names, row counts and source hashes in a native review. It does not read a
directory or mount a selected file into the runtime.

The optional runtime needs a locally installed Docker engine. Run this explicit
setup command from the source checkout once for the current runtime version:

```bash
./scripts/setup_analytics.sh
```

Setup downloads the image and its declared Python dependencies. Application
startup and ordinary chat never build or download that image. The running
container has no network, host-file mounts, account credentials, package-install
capability or application bridge. The host pins its image and protected runtime
assets, checks Docker's applied configuration, and verifies the container's
kernel controls before sending datasets or code. Unsupported protection or
cgroup configurations prevent startup.

The image includes pandas, NumPy, matplotlib, SciPy and openpyxl. `datasets[id]`
contains the selected immutable table and `df` is a copy of the first table.
Imported values initially remain strings so code must convert types explicitly.
Variables persist across approved cells. Use `print()` for text, matplotlib for
figures, and `OUTPUT_DIR` for exportable output. Python fences from completed
assistant messages can be loaded into the editable review field.

To let the model use that session, select it in **Turn tools**. The model gets
`analytics.status` and `analytics.run`; each proposed cell still requires native
approval of its exact source. Successful outputs include actual execution
receipts and opaque artifact IDs. Chart viewing decodes and re-encodes supported
rasters; file export requires a native destination. The session has no arbitrary
host-path or automatic export tool.

Limits include three selected snapshots, a combined 32 MiB parsed import,
1 GiB container memory, two CPUs, 45 seconds per cell, 24 cells, and a 15-minute
session lifetime. Text and artifacts have separate byte/count bounds. Timeout,
lost request identity, cancellation or an uncertain result ends the kernel.
Uncertain code is never automatically replayed. Export files before stopping
or expiry; code and receipts can be saved separately.

## Coordinated repository work

Use **Repository tasks** to select and separately authorize up to three project
folders. The normal official Codex runtime requirements still apply. Each
repository gets an independent runtime with only its own readable/writable
root. Parent/child and overlapping folders are rejected; the single Local work
grant cannot overlap a repository grant.

Select the intended repositories in **Turn tools**, then describe the complete
change in the ordinary composer. `code_projects.list` exposes only that turn's
selection. `code_projects.run` accepts up to six named tasks with explicit
dependencies. Independent repositories run concurrently; tasks in the same
repository serialize. A task whose dependency failed is blocked. Bounded
dependency reports are supplied as untrusted evidence, without adding access
to the other repository.

Actual command, diff, runtime and task events are recorded in the conversation's
Activity. Continuation threads are bound to the account, conversation and
repository grant. Temporary chats use ephemeral runtime state. Stopping the
conversation cancels its selected repository agents and waits for started
children to be cleaned up. Disconnecting the account revokes all grants.

Network access, installs, remote publication and sandbox escalation remain
disabled in these agents. Use existing separately reviewed publication tools
for an external change. A completed agent turn is not proof of passing tests;
the final response must refer to observed command results and remaining issues.

## Passage-level memory and task continuity

The existing explicit recall and persistent-index switches remain off unless
enabled by the owner. Existing indexed-prefix records migrate to passage records
with exact source offsets, complete-body fingerprints and source lengths. The
index stores derived vectors rather than another copy of conversation text.

Bounded sampling includes the opening, ending and distributed interior passages
of long messages. Tail-first incremental builds can retrieve facts that the
previous 900-character opening could not represent. Repeated requests expand
the index within its account, candidate and per-turn budgets. Coverage is
reported as sampled passages and source-message counts, not exhaustive recall.

Every lookup checks the current account, project, source status, body fingerprint
and embedding-model identity. Edits, deletion, archiving, project changes and
opt-out invalidate or remove inappropriate vectors. Native embeddings are
language/model-specific; detecting a different language does not make vectors
from unrelated language spaces comparable. Unsupported semantic cases retain
the established lexical fallback.

Short follow-ups can retain the earlier task and later explicit user constraints
with bounded source spans. Long or truncated source history remains labelled.
Execution guidance uses only actually registered tools: Python computation and
repository mutation are not inferred from document-preview capabilities or from
a skill's recommendations.

## Reviewed voice requests become ordinary tasks

From the linked real-time voice panel, **Review spoken task** ends active audio
and freezes its completed captions. Choose a completed user caption, edit the
request, and review the exact text, model, attachments and current turn settings.
Running it starts the ordinary conversation task path. Audio-session app access
does not become a text-task permission.

The voice panel tracks the exact task and assistant message, follows an authorized
continuation, and shows saved results with completed, stopped, paused and failed
states kept distinct. A newer unrelated message cannot be mistaken for the
spoken task's result. Read-aloud uses the existing deliberate native speech
action. Returning to a live audio session is a separate user action.

On-device file transcription and composer dictation retain explicit
review/use/send steps. Closing, canceling, changing chats or switching accounts
invalidates pending results; late callbacks cannot insert a previous transcript
into the current conversation. The original failing browser test now exercises
that actual review flow.

This is a reviewed handoff, not simultaneous unrestricted voice/tool execution.
Real-time audio still needs its separately configured API connection; this
change does not supply plan voice entitlements or continuous camera capture.

## Recurring responsibility checks

Open **Responsibilities**, choose an active objective, and select **Schedule
read-only check**. Review the model, read-only app selection, web setting and
first time. The repeat interval is the objective's reviewed cadence. Composer
app/web selections are not silently copied to the schedule.

Creation atomically records the schedule, source binding and responsibility link.
Each run refreshes bounded saved evidence from the approved linked work and
schedules. Local evidence changes can trigger the existing change notification
flow even when the model makes no connected-app call. The monitor excludes its
own schedule from its evidence to avoid self-triggered notifications.

Changed objectives, cadence or source identities, removed sources, and paused
or removed responsibilities stop the check before further model/tool activity.
Changing those inputs requires a new reviewed schedule. Interrupted or failed
runs pause rather than automatically retrying. Ordinary schedule controls and
durable receipts remain available.

These checks run on an awake, online, signed-in Mac. Running while the application
is closed needs the separately enabled macOS background agent. Existing remote
worker support remains independently provisioned and read-only; this update
does not deploy hosting, copy native credentials or provide a cloud scheduler.

## Browser recovery and workbook calculation

Browser control search now works through the actual model dispatcher. Actions
consume their current control handles before awaiting effects. If a page changes,
a click times out or a form batch partly completes, the result records its
uncertainty and offers fresh evidence rather than reusing stale handles.
`browser.recover` reads current tabs and a fresh snapshot without replaying an
action, reloading the page or assuming login succeeded. Previously uncertain
actions remain uncertain for continuation/replay protection.

Workbooks can use internal forward cell references and references to later
worksheets. A bounded dependency graph evaluates the supported numeric formula
subset in dependency order. Circular dependencies are rejected before export.
External workbook references, dynamic references and unsupported functions
remain restricted; uncalculated or invalid results are explicitly reported.
This improves editable local workbooks without claiming universal Excel fidelity.

## Verification and remaining requirements

Run `./verify.sh` for the offline suite. Required browser CI exercises the
composed application, including consent, selection and late-result interactions.
The separate `analytics-runtime` job builds the declared image and runs real
stateful pandas/matplotlib, artifact integrity, environment isolation and network
denial smoke checks. Existing isolated-preview and Intel/Apple Silicon packaging
jobs remain enabled. A skipped check is not a passing live test.

This update does not implement hosted public links, simultaneous multi-user
editing, a public plugin/assistant marketplace, a managed always-on cloud agent,
universal Office round trips, continuous camera sessions, or OpenAI service
entitlements. Existing instruction packages, MCP connections, assistants, rich
data components, local Space and separately provisioned remote work remain
usable. Matching the hosted ChatGPT experience still requires actual account,
provider, model-quality and device acceptance checks; source code and test counts
alone cannot establish that match.
