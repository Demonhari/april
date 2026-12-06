# APRIL 2.7: connected work, voice and recovery

Version **2.7.0**, build **20700**, extends the existing personal macOS app.
Intel and Apple Silicon remain supported. Text uses the account's documented
ChatGPT sign-in/plan path; there is no paid text API-key fallback. Existing
history is preserved through additive SQLite changes.

## Task plans that expose the work and its evidence

Work, Research and Code can create a durable dependency plan with step titles,
acceptance criteria and explicit prerequisites. The plan is visible in Activity.
Progress updates reference recorded receipts from the same run. A stale revision,
missing prerequisite or unrelated receipt cannot silently complete a step.
Changing the goal or a completed prerequisite invalidates affected downstream
claims. Planning/configuration entries do not count as work evidence.

The model can mark a result ready for review; it cannot convert its own claim
into owner acceptance. Existing work review, write receipts, cancellation,
concurrent chat isolation and uncertainty barriers remain in force. Follow-ups
retain more of a relevant ongoing goal while unrelated questions start fresh.

Tools now includes two independent optional controls:

- **Semantic task matching** uses installed macOS sentence embeddings when
  available, alongside multilingual lexical matching. The preview reports the
  actual method and fallback. No model downloads or external router requests
  occur. Tool availability still comes from the explicit current selection.
- **Automatic thinking effort** applies only when the effort picker is Auto.
  A local task hint chooses a supported level up to high. The account's catalog
  restrictions and an explicit manual choice take precedence. The selected
  level and explanation appear in Activity as configuration, not evidence.

The preview inspects current text/settings locally. It sends no conversation and
does not enable connected apps, web, execution or memory. Language and task
matching are heuristics, not a new underlying language model or a quality score.

## Memory review across related wording

Approved memory review now considers related statements across different keys,
with bounded lexical and optional native semantic candidates. Method and coverage
remain visible. Suggested relationships do not prove agreement or contradiction.
The owner still reviews a revision-bound change before an approved fact changes.
Scopes, expiry, pinning, provenance and account isolation remain intact.

## Optional voice linked to a saved conversation

The real-time Voice panel can explicitly link a session to the current ordinary
saved chat. Select any combination of a bounded completed-message snapshot,
approved memory, connected read-only apps and live captions. Native review states
which context is about to be shared before microphone capture begins. Other chats
and existing attachments are not included implicitly. The original independent
audio mode and normal on-device voice remain available.

Each concrete connected-app read is validated against a fixed read schema and
reviewed natively. A session is bound to its account, connection identities and
generation. Interruption, revocation, sign-out or End invalidates ongoing reads.
The audio path does not gain external writes, desktop/browser controls, execution,
image generation or extensions. Reads are bounded to twelve per session.

Optional captions remain in memory until explicitly reviewed and saved once in
the linked chat. A stale chat revision cannot accept an old transcript review.
Interrupted assistant speech retains an incomplete status. Unsaved ended-session
captions expire after fifteen minutes and are cleared by account/lifecycle reset.
APRIL never saves raw microphone audio.

A linked session also accepts explicitly reviewed local images, screen captures
and selected video frames. Each submission includes a question; frame metadata
retains reviewed timestamps and coverage. Limits apply to individual submissions
and the session. These are still-image questions, not continuous camera capture,
live video or audio understanding of a selected video file.

Real-time audio and optional transcription use separately configured API access
and billing. Protocol and lifecycle tests use controlled offline fakes. Actual
microphone routes, echo cancellation, latency, language quality, provider
entitlement and speech recognition need the live checks in
[ON_MAC_ACCEPTANCE.md](ON_MAC_ACCEPTANCE.md).

## Interactive outputs and reviewed layout repair

`april-layout` composes up to eight supported data components into a coherent
one- or two-column response. Existing component validators still apply; nested
layouts and arbitrary executable content are rejected.

`april-scenario` defines named numeric inputs and arithmetic outputs. The owner
edits values and explicitly calculates locally. Expressions are parsed through a
small arithmetic allowlist with complexity, magnitude and error bounds. They
cannot import modules, invoke functions, access attributes, execute scripts or
make network requests. Inputs, units and assumptions remain visible, and an
edited scenario is not an observation or a verified prediction.

**Suggest layout fixes** creates a deterministic proposed copy of supported
Office/PDF specifications. Repairs preserve text and numeric content, explain
changes, and retain unresolved warnings. The owner can render pages from the
exact exported proposal through the existing artifact review workflow and save
the reviewed bytes. A local content preview and heuristic design diagnostics
are not evidence that a page has been visually inspected. Some page renderers
require an optional native/Office runtime; failures are reported explicitly.

Completed response HTML is reused through a bounded in-memory cache to avoid
rendering unchanged messages on every state poll. Cache entries are isolated by
owner/chat/message/content and cleared on account reset. Streaming text renders
fresh. This change has correctness tests; no measured latency improvement is
claimed without a device benchmark.

## Browser handoff for manual steps

The browser can hand the current approved page to the owner. During handoff,
all model browser reads/actions, snapshots, download collection and profile
snapshots pause. The current work segment stops before later calls, including
automatic continuation. APRIL shows a persistent **Resume browser** control.

Resuming requires native review of the current page's origin. It rejects stale
handoff IDs, changed accounts, closed tabs and changed pages during approval.
Old DOM/frame/visual controls are discarded. A follow-up continues with a fresh
snapshot; no action is replayed and successful login is not inferred from the
Resume button. Existing origin/network restrictions continue during the manual
step, so unsupported authentication navigation may still require separate setup.

## Durable, bounded remote-job recovery

Worker protocol version 1.1 persists whole bounded read receipts and checkpoints
during execution. A process interruption leaves an incomplete job and retained
observations. The server does not automatically restart interrupted work.

**Review and continue** creates a new read-only run with the original task,
model, selected providers and web setting after native review. A digest binds the
reviewed evidence; current server scopes are checked again. Stable request IDs
and retained continuation receipts prevent a repeated or uncertain submission
from silently becoming another child run. No stored raw tool call is replayed.
Original incomplete output retains its status. Oversized/older evidence is
explicitly omitted under bounded recovery limits.

Jobs default to one segment and fifteen minutes. An owner may review longer
limits of up to twelve segments over 120 total minutes. Automatic segments stop
when successful evidence stops changing. Recurring schedules pause on unfinished
outcomes. Worker hosting, persistent storage, credentials and token rotation are
still separate setup; the desktop update creates no server or cloud identity.
Upgrade/restart the worker and reconnect it to expose the new capabilities.
See [REMOTE_WORKER.md](REMOTE_WORKER.md).

## Evaluation and release validation

The response catalog expands to 100 authored cases covering language, reasoning,
follow-ups, source use, memory, tools, artifacts, voice, browser handoff and work
recovery. Exact prompts, setup manifests, required observations and review
criteria make matched comparisons reproducible. Text cases can use the existing
explicitly reviewed runner; manual cases require real tool/device/file evidence.
No live provider calls or ChatGPT captures are invented by adding these cases.

Offline checks cover scope, lifecycle, stale reviews, arithmetic, rendering,
database persistence, durable task plans and interruption behavior. Composed UI
tests exercise the packaged application in Chromium when the runtime is
available. CI also builds both macOS architectures and runs existing native and
isolated-preview smoke checks. Consult the exact commit's CI and actual on-Mac
acceptance results before treating an optional service/device workflow as ready.

## Boundaries of this release

A desktop client does not replace the selected model's intelligence or inherit
ChatGPT's private memory, conversations, hosted agents, voice service or service
entitlements. This release does not provision a public account backend,
collaborative cloud workspace, mobile app, managed coding VM, public sharing
service or Developer ID signing credentials. These require separate product and
infrastructure work. The implemented improvements are listed with their practical
limits in [PARITY_STATUS.md](PARITY_STATUS.md).

Quit APRIL, pull the updated `main`, run `./update.sh`, and reopen the app. Optional
workers are updated separately. Existing chats and settings remain local.
