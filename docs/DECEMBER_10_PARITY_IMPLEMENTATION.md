# Unified workflows, private conversations and connected work

This change extends the current `main` implementation in one integrated batch.
APRIL remains a personal macOS desktop application. The selected model supplies
underlying intelligence; application features do not establish equivalent model
quality or inherit hosted ChatGPT entitlements.

## Implemented workflows

| Area | Behavior | Entry point |
| --- | --- | --- |
| Unified composer | Auto chooses Chat, Work, Code or Research from the submitted request, relevant current-chat context and selected materials. Activity records the actual choice. A resumed task keeps its original workflow. | Header **Auto**; **Tools & options → Task assistance → Preview task choices** |
| Automatic preference memory | A separate account opt-in activates new recognized standalone language, reply-style, units or timezone preferences. The exact user quote and source are retained. Conflicts and other facts remain suggestions. | **Memory → Automatically save clear language, style, units and timezone preferences**, followed by native review |
| Private conversations | A separate passphrase-protected authenticated encrypted store holds new private chats, attachments, documents and receipts. Locking revokes access and clears the UI. | Sidebar private-chat setup, **+ Private**, **Lock now** and unlock controls |
| Voice session app reads | The owner can authorize selected read-only app tools once for a bounded audio session. Individual native review remains the default. | **Voice → Real-time audio**: link a saved chat, select apps and choose **Authorize selected read-only apps for this voice session** |
| Spreadsheet editing | Copy/fill ranges with translated relative formulas, preserved absolute references and typed literals. Additional lookup, text, type and numeric date functions are available in local previews. | **Space → Workbook → Copy and fill formulas**, then inspect and **Save revision** |
| Plugin catalogs | Load a bounded catalog file or explicitly reviewed public raw GitHub/Gist catalog, inspect provenance/manifests and install selected packages using native review. Export and clearing are available. | **Capabilities → Plugin packages → Discover workflows → Load or share a plugin catalog** |
| Calculated routes | A separately configured HeiGIT openrouteservice adapter calculates driving, walking and cycling routes through explicit named stops. Replies contain validated route data and an interactive local route diagram. | Connect the route provider in **Live information**, select Web and review the exact request |
| Inbound email tasks | Verified SES/SNS mail creates the operator's fixed read-only job. Signature/authentication checks, exact mailbox allowlists and durable deduplication protect intake. | Configure the optional worker using [EMAIL_SETUP.md](../deploy/remote-worker/EMAIL_SETUP.md); inspect deliveries in its APRIL panel |
| Worker health | Inspect configured model/provider credential expiry and queue health without returning tokens. Known expired credentials stop work before inference; inbox receipts remain account scoped. | Remote-work health and inbound-delivery refresh controls |

## Routing preserves selected permissions

Auto chooses a workflow, not credentials, models or a spending tier. When Web is
off, research-like requests use only selected local/provider sources. Auto does
not enable execution, a browser, connected apps, extensions, Python or images.
Explicit effort and bounded continuation choices remain in force. Adaptive
effort remains a separate option constrained by the account's model catalog.

Continuation records retain the effective mode and Auto preference. Resuming
does not reinterpret a checkpoint as a new request or acquire a new grant.
Automatic private turns stay inside the private conversation's smaller scope.

## Memory activation requires a whole-message preference

Saving starts only after an explicit native account opt-in. The entire submitted
user message must match one recognized preference statement. A line extracted
from a translation task, customer quotation, code example or multi-sentence
message cannot activate a memory. Timezones must be valid IANA names. Arbitrary
wording and appended instructions remain reviewable suggestions. A message
opting out of remembering cannot supply extracted or model-categorized memory
suggestions.

Automatic activation never supersedes an existing or rejected memory sharing
its key. Owners can inspect, edit or delete every record. Manual edits change
the origin label while retaining the original source. Turning off automatic
suggestions also revokes preference auto-save. This authorization is separate
from portable account-profile settings and cannot silently follow an import.
Private and temporary conversations do not feed this workflow.

## Private-chat scope and lifetime

Private chats are not ordinary-history records with hidden titles. Their source
content stays outside normal chat search, cross-chat recall, memory extraction,
project transfers, folder sync, schedules, notification previews and hosted
imports. The passphrase is entered in native secure fields and never reaches
the WebView or model prompt.

The vault locks after five minutes without owner interaction, on supported
macOS app/session inactivity notifications, account change and application
close. Polling alone does not renew access. Locking cancels private tasks,
invalidates stale operations and clears rendered content, pending files, drafts
and review state. Native-notification availability is disclosed; **Lock now**
remains available.

Private chat supports ordinary model responses, reasoning, selected attachments,
public web/GitHub reads, private document edits, forks and follow-ups. Shared
connected tools, stored assistants, voice, local execution, background work,
shared memory and image generation are unavailable there. Tool restrictions
apply to actual dispatch, including synthetic calls to unadvertised tools.
Exports recheck the account and unlocked source after the native file dialog.

There is no passphrase recovery. This feature protects new private chats, not
old backups or previous exports of ordinary conversations. Submitted requests
still go to the selected model provider. Explicit file exports and clipboard
copies leave vault protection. See [PRIVATE_CHATS.md](../PRIVATE_CHATS.md).

## Bounded voice access

The optional session read grant is reviewed at Start with the exact app/tool
set, duration and separate audio billing. It allows at most twelve bounded
read attempts. Each read validates the original provider identity, schema and
current session before token acquisition and after completion. Ending audio,
account changes or replacing/disconnecting the selected connection revokes
access. Revoked/interrupted results cannot reach the audio model. This grant
adds no external writes, browser control, code execution or image submission.

Voice-task handoff and concurrent tasks retain their own selected tools and
action reviews. Recognition, echo cancellation and natural-conversation quality
still require live macOS and microphone acceptance.

## Connected services and remaining boundaries

See [the artifact/catalog/route guide](DECEMBER_ARTIFACTS_CATALOG_ROUTES.md) for
formula limits, catalog schema and route setup. The [worker guide](../REMOTE_WORKER.md)
and [email setup guide](../deploy/remote-worker/EMAIL_SETUP.md) describe actual
deployment configuration, explicit SNS subscription confirmation, authentication
requirements, delivery receipts and recovery. Incoming email cannot replace
the fixed server model/tool/job scope; the worker sends no replies.

The repository does not provision AWS resources, a mailbox, DNS/TLS, hosting,
provider subscriptions or credentials. The following also remain outside this
implementation:

- A managed always-on coding/browser service, isolated runtime provisioning,
  hosted OAuth issuance and automatic server credential renewal.
- A public moderated plugin marketplace or publisher certification service.
- Hosted simultaneous multi-user document editing; encrypted transfers and
  explicitly enabled folder sync remain the desktop sharing paths.
- Full Excel recalculation, Office pixel fidelity, live map tiles/traffic/transit
  navigation and continuous audio/video capture.
- Proof of ChatGPT-level reasoning, latency or reliability. The existing paired
  evaluation workflow requires actual captures and human review.

## Verification

New behavioral tests cover workflow routing and continuation, whole-message
memory activation, voice revocation, real encrypted-store round trips, stale
UI/native requests, email signatures/MIME limits, durable job deduplication,
formula copying, catalog review binding and route contracts. Existing guards
remain in place.

`./verify.sh` is the full offline gate. GitHub Actions also requires Chromium UI
interactions, isolated preview/analytics runtime smoke checks and Intel/Apple
Silicon application builds. Browser/device/live-provider outcomes remain
separate from deterministic unit-test results.
