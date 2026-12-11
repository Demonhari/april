# 12 December: connected desktop workflows

This update builds on existing APRIL workflows. The visual plugin editor,
responsibility research schedules, browser handoff, office exports and code
workspaces were already present. Their existence alone does not establish
ChatGPT parity; this change adds concrete execution paths and saved evidence.

## Implemented

| Area | Result | Where to use it |
| --- | --- | --- |
| Recording analysis | Native selection, explicit question/media/budget review, direct audio input, client video metadata/frame/soundtrack reads, cancellation, immutable source hashes and local result receipts. Original video stays local. | Recording analysis in Capabilities; choose a saved conversation and recording. |
| Current model compatibility | GPT-6.3 Astra reasoning/context defaults apply only when the account model catalog offers the model. Explicit catalog limits win. | Existing model picker and generation settings. |
| Personal context profiles | Draft summaries from exact selected approved memory revisions, require exact supporting quotes, review the proposed profile once, invalidate it when sources change, inject only statements relevant to selected memories. | Memory profile controls in the memory dialog. |
| Profile refresh | Native-reviewed schedules create new unapproved drafts using selected memories and text inference, without app/web/execution tools. Changed source scope stops the schedule. | Memory profile refresh schedule. |
| Responsibility checks | Show existing monitor health, source/objective changes, result links and blockers; pause/resume the exact selected schedule through reviewed controls. | Responsibilities. |
| Linear and ClickUp actions | Create, update and comment on issues/tasks using fixed schemas. Updates/comments require the observed update time; local review binds the payload, account, conversation, connection identity and current grants. | Connected apps and the normal reviewed-action flow. |
| Visual plugin drafts | Persist incomplete editor forms, report validation problems, guard revision conflicts, show exact prior/proposed content at install, retain installation provenance. Drafts grant no tools or credentials. | Plugin packages editor. |
| Worker email delivery | Re-read a verified completed inbox task, edit the draft, prepare the exact recipient/subject/body using an existing mail connection, and approve one desktop send with a saved outcome receipt. | Hosted worker task inbox. |
| Deployed page observations | After native review, refresh the recorded Render deployment's commit/status, inspect up to six same-origin visible-text checks through the approved browser, refresh deployment status again and save the observations. | Coding workspace → Website build and publication → Observe live pages. |
| Approval integrity | Recheck real stored write permission and connection identity before native review, after review and after token refresh. Changed account/connection/grants invalidate the review; uncertain effects are never automatically retried. | All normal reviewed external actions. |

The hosted worker stays read-only. Mail is sent from an existing locally
configured Gmail or Microsoft account after its own native approval. This is a
new plain-text message; no mailbox thread identifier is invented from an inbound
SES/SNS receipt. Provider acceptance is recorded separately from delivery.

Linear and ClickUp lack an atomic version condition on the implemented writes.
APRIL checks the observed timestamp immediately before the operation, but a
concurrent remote edit can still race that check. Provider subscriptions,
mentions and watcher notifications may notify other people; the review says so.

## Setup and limits

Recording analysis is an explicitly separate, billed OpenAI API workflow. It
does not reuse ChatGPT sign-in credentials or become a fallback for normal
text. FFmpeg and FFprobe must be installed for local media inspection. The
request and decoder limits, supported formats, transport, and setup are in
[RECORDING_ANALYSIS.md](RECORDING_ANALYSIS.md).

Profile summaries are model proposals. Exact quote matching proves that a quote
occurs in the selected source; it does not prove that every summary sentence is
entailed by that quote. The native review displays the proposed wording and
sources before a profile can influence subsequent requests. Background refresh
never replaces the approved profile by itself. Local schedules require an awake,
connected, signed-in Mac or an independently provisioned compatible worker for
the worker's own read-only tasks.

Live page checks observe only the browser's bounded visible text. Redirects to
other pages, changed tabs/frames, handoffs, dialogs, different accounts and
changed deployment status prevent a successful observation. The check uses the
existing browser's origin/network policy and current sign-ins. It never fills
or submits forms, resolves dialogs, or retries uncertain actions. A phrase
match does not establish form behavior, accessibility, authentication, purchase
flows, or every aspect of a deployment. The provider status/commit is evidence
from Render; it is not a cryptographic attestation of bytes served by a CDN.

New database tables are additive and account-scoped. Private conversations do
not gain these shared capabilities. Credentials remain native/Keychain-only;
no local API key, user media, provider write or live mailbox send is needed by
the offline tests.

## Verification

`./verify.sh` remains the repository's offline release gate. The existing CI
requires real Chromium for composed UI tests and separately exercises preview
and analytics containers plus Intel/Apple Silicon app builds. No gate or guard
test is disabled by this update.

Targeted tests cover source and account changes during profile/recording work,
malformed media reads, bounded decoding, persisted editor revisions, fixed
provider schemas, stale remote edits, revoked action grants, receipt-bound mail
drafts, website redirects/dialogs, concurrent browser access and changed
deployment evidence. The new browser tests exercise actual bundled controls,
late-result invalidation and inert rendering when Chromium is available.

These tests do not claim live OpenAI, Linear, ClickUp, mailbox, Render, microphone
or owner-machine acceptance. Run the relevant on-Mac checks with the intended
accounts after installation. A skipped runtime check remains unverified.

## Remaining platform and quality boundaries

This source update does not provision a managed coding VM/browser fleet,
distributed always-on agent service, collaboration/account backend, public
plugin marketplace, continuous camera capture, booking/health/finance provider
contracts, or unlimited Office format fidelity. Those require additional
infrastructure, provider access, product scope and acceptance work. The local
Space editor, isolated runtimes, browser, selected information providers,
artifact editors and independently hosted read-only worker remain available
within their documented scope.

The repository includes matched response-evaluation workflows, but measured
ChatGPT quality/latency parity requires real paired captures and human scoring.
No percentage of parity is inferred from feature counts or passing tests.

## API references checked for this update

- [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
- [Sign in with ChatGPT preview limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Audio understanding](https://developers.openai.com/api/docs/guides/audio-understanding)
- [Client video understanding](https://developers.openai.com/api/docs/guides/tools-video-understanding)

The sign-in preview supports model-compatible text, image and file inputs, but
excludes audio/video input and the Files/transcription APIs. This is why the
new recording workflow has a distinct reviewed API connection.
