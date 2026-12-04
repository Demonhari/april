# APRIL 2.0 — personal macOS work assistant

APRIL combines ChatGPT sign-in and local conversation history with repository
investigation, connected apps, persistent writing, research, and explicitly
enabled local execution. It runs on Intel and Apple Silicon Macs. SQLite stays
the local source of truth; credentials stay in macOS Keychain.

The December 2026 capability release adds reviewed memory, work dependencies,
native app control, a coding workspace, reusable skills, richer artifacts,
service monitoring and local privacy controls without changing text sign-in.
Some capabilities need an optional runtime, a macOS permission, or a
separate service connection. APRIL does not inherit every hosted ChatGPT feature
or import ChatGPT conversations, memory, projects, or entitlements.

See [UPGRADE_NOTES.md](UPGRADE_NOTES.md) for the feature-by-feature implementation,
setup requirements and remaining hosted/platform boundaries.

## Run or update on your Mac

Use macOS with Python 3.11–3.13. The launcher locates a compatible interpreter,
including when Conda's default Python differs. Set APRIL_PYTHON to select one.

    git switch main
    git pull --ff-only origin main
    ./run.sh

To build a local standalone application:

    ./install.sh
    open .april-build/dist/APRIL.app

Quit APRIL before running ./update.sh to rebuild an existing checkout. Builds
are local and ad-hoc signed by default. They do not overwrite a separately
installed APRIL.app or migrate/delete its data. The archived previous
architecture remains on archive/april-legacy.

For distribution, use your own Developer ID Application identity and an existing
`notarytool` Keychain profile:

```bash
APRIL_SIGN_IDENTITY='Developer ID Application: Your Name (TEAMID)' \
APRIL_NOTARY_PROFILE='your-notary-profile' ./scripts/release.sh
```

The script signs the bundle with hardened runtime, submits it to Apple, staples
the accepted ticket, verifies Gatekeeper acceptance and creates a ZIP/checksum.
It needs real Apple credentials and macOS; adding this script does not itself
notarize a build. CI builds separate Apple Silicon and Intel applications and
provides ad-hoc-signed test artifacts.

## What changed

| Area | Current implementation |
| --- | --- |
| Repository investigation | Pinned nested traversal, literal source search, continuing file ranges, issues, PR conversations/reviews, changed-file patches, branches and CI evidence |
| Memory and context | Opt-in local suggestions, reviewed structured memories, source provenance, conflict resolution, revision checks and durable extractive conversation digests |
| Work and research | Dependency DAG/readiness checks, recovery plans, bounded independent research workers, source/domain controls, execution evidence and action receipts |
| Coding workspace | Selected-folder explorer/editor, SHA-based conflict checks, raw-text Git diffs, bounded checkpoints and reviewed rollback; optional official Codex app-server for commands, tests and analysis |
| Writing | Saved drafts, revision history, conflict checks, selected-passage revision, restore and side-by-side rendered Markdown preview |
| File creation/editing | DOCX/PDF, XLSX charts/formulas, PPTX layouts/notes, reviewed Office edits, reusable templates and data-only artifact previews |
| Knowledge | Local PDF/Office indexing, selected image and scanned-PDF OCR, opt-in project retrieval and on-device semantic recall |
| Voice | On-device speech, configurable endpointing/voice/rate/volume, explicit send, interruption, audio-file transcription and system audio routing |
| Desktop | Explicitly selected macOS app, bounded Accessibility snapshots, expiring control IDs and native review of actions/window captures |
| Browser | Eight-tab visible Chromium, reviewed interactions/uploads/downloads, optional encrypted remembered sign-ins, exact-origin localhost previews and optional same-origin WebSockets |
| Images | Optional separately connected Images API generation/editing, with native billing approval for each request |
| Extensions and skills | Streamable HTTP MCP, bearer or registered-public-client OAuth/PKCE, per-tool allowlists, reviewed calls and reusable per-turn instruction skills |
| Interactive responses | Data-only sortable/filterable tables, comparisons, local quizzes, reviewable forms, charts and calculators |
| Scheduled work | Durable read-only schedules, evidence-change/match monitors, notification history and optional macOS background agent |
| Sharing and sync | Encrypted project bundles, manual or opt-in automatic folder sync while open, with preserved conflicts |
| Privacy and maintenance | Optional AES-GCM local history vault, failure recovery, content-free diagnostics, release checks and signing/notarization scripts |

Open **Capabilities** to configure optional services. **Turn options** chooses
which configured capabilities a particular request can use. Settings and stored
connections do not give every turn blanket access.

## Chat and account isolation

Continue with ChatGPT uses the documented browser OAuth flow with PKCE, verified
identity and explicit plan-usage consent. Text inference uses the public
Responses API with store=false and the models available to the signed-in
account. It does not scrape ChatGPT, reuse browser/Codex credentials, or fall
back to a paid text API key.

Conversation controls include search, archive/restore, rename, branching,
edit-as-branch, stop, retry, local export, project instructions, editable memory
notes and temporary conversations. Incomplete model responses remain incomplete
and are excluded from completed assistant history on retry.

Data lives under ~/Library/Application Support/APRIL Chat. Ordinary chats and
file copies are account scoped. **Privacy & updates → Enable encrypted history**
replaces the ordinary SQLite file with authenticated AES-256-GCM snapshots and a
Keychain-held key. All database-backed chats, files, memories, drafts, schedules
and checkpoints are covered. The active database stays in memory; snapshots are
bounded to 256 MiB. Migration keeps an encrypted recovery copy of that moment.
Normal transactions and final responses are durable; incomplete streaming
updates are coalesced at a two-second cadence as deltas arrive. Failed persistence
restores the last confirmed state or pauses writes when the outcome is uncertain.
Exports and browser sign-ins have separate storage. Keep passphrase-protected
project exports for recovery on another Mac; the vault needs this profile's key.
Temporary conversations and their documents/evidence stay in memory.
Explicitly exported files and changes made in a user-selected execution folder
remain on disk even when a conversation is temporary.

OAuth credentials use local.april.chat.oauth. Other providers, optional image
credentials and extension credentials use separate, account-scoped Keychain
entries. Tokens do not enter the WebView or model prompts. Sign out disconnects
the account without deleting history. Provider grants can be revoked through
each provider's settings.

**Memory** lets you add, edit, approve, reject or remove structured memories.
Automatic suggestion extraction is off by default and conservatively recognizes
explicit user preferences; suggestions do not enter prompts until approved.
Conflicting values must be resolved, and source/revision information is retained.
**Context** shows a deterministic extractive digest of completed conversation
messages. It preserves source IDs and role labels; an old assistant statement
does not become a verified fact because it appears in a digest.

## Work, Code and Research

Ordinary repository questions retrieve a pinned initial snapshot and can then
request more evidence. GitHub line reads, directory discovery and source search
report bounded coverage and truncation; the app does not claim to have inspected
an entire repository when only selected files were read. Public inspection needs
no GitHub token. Selected private access uses only the authorized GitHub token.

Chat allows up to 8 tool rounds and 18 function calls. Work, Code and Research
allow up to 20 rounds and 48 calls. Parallel research permits up to three
independent questions per delegation and six per turn; each child is restricted
to selected read sources, with its own smaller limit. Research supports optional
web-search domain filters and an owner-written plan. Account/model support and
plan limits still apply.

Activity shows saved steps, source evidence, checkpoints and provider receipts.
Run/resume uses those records as context. A completed model response puts a work
item into review; proposals needing external approval remain awaiting approval.
Blocked, failed and interrupted work are distinguished. Mark complete records
the owner's review; it does not execute a pending proposal or invent test proof.
Provider write receipts distinguish a created deployment from a successful
running deployment, and uncertain outcomes must be checked before retrying.

Set **Prerequisites** on work items to build a dependency graph. Cycles,
cross-account links and missing tasks are rejected. A task becomes ready only
after its prerequisites are reviewed complete. **Run next ready task** starts
one task through the existing review flow. Recovery plans include the last
checkpoint, failed/interrupted steps and uncertain receipts that need a provider
outcome check. This is bounded resumable work, not an unattended write queue.

### Optional local execution

Install a current official Codex CLI from the
[Codex installation documentation](https://developers.openai.com/codex/cli/).
In APRIL, open Capabilities → Local work, choose the intended project folder,
and approve its scope. Enable local work in Turn options for the task.

APRIL starts an isolated app-server using the current APRIL ChatGPT token. It
does not read an existing Codex login, inherit API keys or load the owner's
Codex configuration, plugins, hooks or connected apps. The selected folder is
the writable workspace, with restricted reads and network access disabled.
Dependencies must already be available locally. Publication uses separately
reviewed provider actions, not shell access to remote services.

The runtime supports editing, builds/tests and local data analysis, streams
actual tool evidence, preserves an execution thread per conversation, accepts
steering while running, and stops when requested. Edits and permitted commands
can proceed inside the explicitly approved workspace. Approval requests emitted
by the runtime use one-use native review; broader/network grants are rejected.
Selected turn attachments are copied into a bounded .april-inputs subdirectory
inside the approved workspace.

APRIL probes the installed app-server schema before inference. A runtime lacking
the required restricted-read sandbox field is rejected with an update message;
ignoring an unsupported field is not treated as isolation. Protocol and boundary
tests use controlled traffic. Authenticated inference and actual macOS sandbox
enforcement still need verification with a supported installed runtime.

Open **Coding workspace** for a native-selected folder's file explorer, UTF-8
editor, Git evidence and rollback history. Saves compare the opened file's
SHA-256 before replacing it atomically. Directory-descriptor traversal excludes
symlinks and credential paths. Git inspection reads stored objects/index entries
and computes text diffs in Python; it does not run repository filters, hooks,
external diff commands or lazy object fetching. Partial clones are refused.

The editor supports files up to 300 KB, lists up to 600 files and captures up to
8 MB per checkpoint. Checkpoints cover captured text files only; rollback keeps
new files and omitted/binary files. It verifies the after-state again after
native approval and creates a recovery checkpoint. Up to 100 checkpoints/48 MiB
compressed storage per account are retained until you explicitly remove copies.
**Run with Codex** sends your command/test/analysis task to the enabled restricted
runtime for the same folder; Activity shows actual command evidence. Saved
coding runs create before/after text checkpoints. Temporary runs do not create
database-backed checkpoints.

## Documents, artifacts and project knowledge

Save a draft into Documents to keep a revision history. Save and restore check
the expected revision, so a stale editor cannot silently replace a newer draft.
Select a passage and request a revision; the model returns a proposal for review
before it becomes the next saved revision.
The rendered preview displays the current Markdown beside the editor without
executing model-supplied HTML or JavaScript.

Structured exports support:

- DOCX and PDF headings, paragraphs, bullet lists, tables and selected image
  attachments.
- XLSX workbooks with up to ten worksheets, typed number formats, bounded
  aggregate formulas, and bar/line/pie/scatter charts. Ordinary string cells stay
  literal. Formula references are restricted to previously supplied content.
- PPTX title, section, bullet, two-column, table, chart and image layouts, with
  optional speaker notes and light/dark themes.
- Reviewed DOCX/PPTX exact text replacement with occurrence checks, and explicit
  XLSX cell edits with optional expected-value checks. The owner selects the
  original and saves a separate edited copy.

Every export uses a native destination picker and overwrite confirmation.
Complex Office files can contain features the document libraries do not fully
preserve; keep the original and inspect the edited copy in the target app.
These editors do not execute macros or model-authored HTML.

The local file library indexes bounded text from PDFs and Office files. Selected
ordinary images can use Apple Vision OCR locally. **Scanned PDF OCR** in the file
library rasterizes selected pages through Quartz and recognizes them with Vision,
up to 20 pages per run; mixed PDFs keep their existing embedded text. Verify OCR
transcriptions. Unsafe archives and malformed/oversized content are
rejected or reported as unavailable instead of being treated as indexed.

**Artifact templates** provides editable document/workbook/presentation examples
with bounded previews before export. Spreadsheet formulas remain validated
typed operations. Rendered tables support local sorting/filtering, quizzes grade
locally, and forms show a response draft before you choose to send it. These are
fixed data components and do not execute generated application code.

Link selected library files to a project and enable project retrieval to send
relevant passages with that project's submitted turns. This is opt-in and
account/project scoped. Conversation recall can include prior user messages and
assistant findings, with role and message provenance; prior assistant text is
explicitly unverified historical context. Optional semantic reranking uses
installed macOS Natural Language sentence embeddings. Unsupported languages or
frameworks fall back visibly to keyword retrieval; no embedding model is
silently downloaded.

## Voice, desktop and browser

Start Voice to authorize an on-device speech session. The Mac must support
on-device recognition for the selected locale. Audio is not sent for cloud
transcription. After a pause, the transcript is submitted to the selected model
and apps, the microphone pauses, and the reply uses the system voice. Interrupt
stops the response/playback and returns to listening; Stop ends the session.
Permission denial and unavailable on-device languages are reported without a
cloud fallback. Native microphone and speech permissions must be tested on the
owner's Mac; the local app bundle contains the required usage descriptions.
Voice settings select an installed voice, rate, volume, language and pause
threshold. **Send speech now** finishes the current utterance. **Transcribe audio**
opens a native file picker for an ordinary supported audio file up to 50 MB and
five minutes, performs on-device transcription, and places text in the composer
for review. It is not submitted automatically. Input/output routing follows macOS
Sound settings, including connected AirPods. There is no wake-word listener or
cloud/full-duplex audio fallback.

**Desktop** lists running native apps; select one and grant macOS Accessibility
permission. Turn options must enable Desktop for each request. APRIL can inspect
bounded app/window/control text and use current expiring control identifiers.
Actions and selected-window screenshots need native approval; screenshots also
need Screen Recording permission. Secure controls are omitted. APRIL does not
grant global keystroke injection, unrestricted mouse control or shell access.
Some apps expose incomplete Accessibility trees and require manual interaction.

To install the optional browser binary:

    ./scripts/setup_browser.sh

Then enable Browser in Capabilities and select it in Turn options. APRIL opens a
separate visible Chromium context; sign into sites there yourself.
It can read bounded page text, capture a viewport and interact with current
control IDs after native review. Password, OTP, card and token fields are
excluded. New sites require approval; every click and typed entry is separately
reviewed. Browser content remains untrusted model input.

Up to eight tabs can be listed, opened, selected and closed, with explicit scroll,
reload and back operations. Uploads use a native-picked ordinary file (up to
25 MB) and destination review; completed downloads are saved through a native
picker (up to 64 MB). **Remember browser sign-ins** is a separate opt-in that
encrypts cookies/site storage with an account-bound Keychain key. It does not
reuse another browser's profile or sync browsing history. **Forget browser
sign-ins** removes APRIL's saved session and closes its active tabs.

Optional local previews require approval for the exact loopback origin and a
port above 1023, with an already-running development server. Network requests,
redirects and subresources are guarded; service workers and unsolicited popups
are blocked. WebSockets are off unless you separately enable approved same-origin
connections. Public pages cannot access local resources. These restrictions may
prevent some sites from working; APRIL reports the boundary instead of silently
expanding browser access.

## Images and MCP extensions

Images use an optional dedicated OpenAI API key entered into a native secure
field, stored in a separate account-scoped Keychain service. **Image requests
use separate API billing.** They are not supplied by ChatGPT text sign-in and
are never a text-inference fallback. Each generation/edit shows the prompt,
model and selected references for native approval before submission. Generated
images are saved with the account's ordinary conversation and can be previewed
or exported. Temporary chats cannot create billed image requests.

Extensions connect only to an explicitly entered Streamable HTTP MCP endpoint.
Tool discovery is shown before use; select the desired connections for a turn.
Each tool call shows its exact arguments for one-use native review, regardless
of the service's own safety annotations. Endpoint credentials stay separate;
HTTP redirects are not followed, and mutations are never automatically retried.
Choose allowed tools per extension. Refreshing discovery disables newly added
or changed tool definitions until you review them. Calls recheck the current
allowlist after approval so a stale review cannot bypass changed permissions.

Bearer authentication uses a native secure field. **Connect with OAuth** supports
public-client authorization code + S256 PKCE using protected-resource and issuer
metadata, state/issuer-checked loopback callbacks, explicit resource audiences
and server/account-scoped Keychain tokens. You must supply a public client ID
registered for that service and APRIL's displayed loopback callback. A fixed
callback port can be selected if registration requires it. Token refresh happens
before expiry; uncertain exchanges are not replayed. Dynamic client registration,
confidential clients, stdio servers and unsolicited server sampling/elicitation
are not implemented.

**Reusable instruction skills** are local account-scoped instructions with
revision checks. Select skills for a turn in Tools & options. Skills grant no
tool access, run no code and do not activate themselves from retrieved content.

## Connected apps and reviewed actions

Connected apps supports GitHub, Render, Gmail, Drive/Sheets, Calendar, Slack,
Notion, Dropbox and Microsoft 365.
GitHub/Render credentials are entered in a native secure field. Google requires
a separately registered Desktop OAuth client with the relevant APIs enabled;
choose its client JSON in the native picker. Select one app or all desired
connected apps for the current request.

Slack, Notion, Dropbox and Microsoft 365 use separately issued service tokens
entered into a native secure field and verified against that service before
saving to Keychain. The prompt lists the required read scopes. These four
connectors are read-only; their tokens do not authorize reviewed writes. Slack
supports conversation/search/thread reads; Notion supports title search, page
properties and block children; Dropbox supports folder/search pagination and
revision-checked UTF-8 reads; Microsoft Graph supports profile, mail, bounded
calendar and OneDrive reads. Permission/tenant restrictions still apply, and
expiring manually issued tokens need reconnecting. The separate generic MCP
OAuth connection does not register a Slack, Notion, Dropbox or Microsoft app
on your behalf.

Reads include pinned repository source, issues and PR evidence; Render services,
logs and deployment status; Gmail search, whole threads and selected bounded
text attachments; Drive filename/content search and Docs text; named Sheets
metadata/ranges; and accessible/selected calendars. Binary Gmail attachments
return metadata through the text reader. Provider limits still apply.

Enable reviewed actions separately for each provider. The model produces a
validated data proposal, never a direct mutation function. Review it and confirm
natively to execute once. Supported operations include:

- Gmail send and verified-thread replies.
- Primary or explicitly selected calendar events, with invitations only for an
  explicit reviewed attendee list.
- New Google Docs from text.
- Pinned Render deployments, followed by separate status verification.
- GitHub issue creation/comments, exact-head PR reviews, PR creation/merge, and
  reviewed text creates/replacements/deletes/renames on a fresh review branch.

Calendar connections created before this update must reconnect to grant the
new calendar.events write scope when selected-calendar actions are desired.
GitHub edit publication still creates a fresh april/review-* branch. It does not
force-push a base branch or claim tests ran. Provider permissions and branch
rules remain effective. A timeout can leave an uncertain outcome; inspect the
recorded receipt and provider state before repeating the action.

## Scheduling, sharing and sync

Schedules store an explicit prompt, model, read-only apps, web-search choice,
first-run time and optional interval. They execute while APRIL is open when it
is idle, with a 15-minute limit per run. Failed/interrupted jobs pause for review rather than automatically
retrying uncertain work. Results appear as saved conversations.

Set a schedule's notification rule to every successful run, changed evidence,
or a literal match. Evidence is taken from the actual read-tool results and
normalized for comparisons; the first observation establishes the baseline.
Observation history shows changes and notification decisions. Monitoring does
not expand the task's original read scopes or authorize external actions.

Enable the optional per-user macOS background agent to check schedules once a
minute while APRIL is closed. It runs the same app in a one-shot background
mode. The Mac must be awake, online and able to use Keychain; the agent does not
wake a sleeping Mac or provide a hosted service. It cannot use execution,
browser, images, extensions or external writes. Scheduled inference consumes
the signed-in account's plan allowance. Disable the agent from Schedules.

Export Project creates an AES-GCM encrypted bundle using a native-entered
passphrase. Bundles contain project conversations, linked files and document
revisions, excluding credentials, approvals, temporary chats and execution
grants. Ordinary import checks account scope. Shared import creates independent
IDs and leaves the sender's instructions and automatic retrieval inactive for
review. Share the passphrase separately from the file.

For multiple Macs, choose a folder already synchronized by iCloud Drive or
another service and use the same passphrase. Sync runs manually, or you can opt
selected projects into **Automatic encrypted sync** every five minutes while
APRIL is open and idle. Sign-out, disconnect or restart ends that session grant.
APRIL exchanges encrypted project snapshots, appends compatible history and
preserves divergent conversations/documents/instructions as conflicts rather
than overwriting them. Unchanged snapshots are not republished. This does not
provide public share URLs, live coediting, automatic deletion propagation or
closed-app synchronization. The passphrase remains only in memory for the
current app session.

**Privacy & updates** also provides content-free diagnostics and an explicit
GitHub release check. It does not silently download or replace the application.

## Verification and limits

    ./verify.sh

The offline suite covers account isolation, OAuth consent/state, stream failure,
repository evidence, connector routing, immutable reviews, documents, indexing,
artifacts, execution protocol/permissions, speech interruption, browser guards,
MCP/OAuth/image transport, interactive UI components, work dependencies,
monitor change detection, storage migration/failure recovery, file-race checks,
rollback, sync and bridge integration.
Tests use controlled fake credentials/transports and do not incur provider
billing. CI runs Python compilation, shell syntax checks, the full offline suite
with an installed Chromium browser, and Intel/Apple Silicon app packaging with
native framework import and code-signature verification.

A real Mac must still verify browser sign-in, authenticated inference, Keychain
prompts, microphone/embedding/OCR availability, sandbox enforcement, optional
browser operation, LaunchAgent execution and a locally built app. Passing
mocked tests is not proof of live provider or macOS compatibility. Native app
control is limited to the selected Accessibility app, and all native permissions
need a live test. Hosted ChatGPT parity, universal Office round-trip fidelity,
public share hosting and an always-on cloud worker are not claimed.

Official service boundaries:

- [Sign in with ChatGPT](https://developers.openai.com/siwc/quickstart)
- [Supported models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Codex app-server](https://developers.openai.com/codex/app-server/)
- [Images API](https://developers.openai.com/api/docs/guides/image-generation)
- [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- [Python SQLite serialization](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.serialize)
- [Authenticated encryption](https://cryptography.io/en/stable/hazmat/primitives/aead/)
- [Apple notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)
- [Slack Web API](https://docs.slack.dev/apis/web-api/)
- [Notion API](https://developers.notion.com/reference/intro)
- [Dropbox HTTP API](https://www.dropbox.com/developers/documentation/http/documentation)
- [Microsoft Graph](https://learn.microsoft.com/en-us/graph/overview)
