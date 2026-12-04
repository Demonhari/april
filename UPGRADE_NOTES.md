# APRIL 2.0 upgrade notes

This release expands APRIL's local macOS workspace. The capabilities below are
implemented in this repository; availability still depends on the signed-in
account, installed tools, service permissions and macOS permissions. A source
change does not give APRIL access to a hosted product's private features.

## Capability matrix

| Area | Implemented | Setup and practical boundary |
| --- | --- | --- |
| Memory and context | Reviewed structured memories, conservative automatic suggestions, source-message provenance, conflict resolution, edit/delete, revision checks, account isolation and durable extractive conversation digests. | Open **Memory** to enable suggestions and approve entries. Suggestions are not used until approved. Extraction recognizes a bounded set of explicit self-statements; it is not a general model-generated biography. Digests retain attributed excerpts and label assistant claims as unverified. |
| Work planning and recovery | Task prerequisites, cycle rejection, topological readiness, **Run next ready task**, prerequisite-result context and a recovery view separating successful actions from uncertain outcomes. Existing parallel read-only research and Codex task delegation remain available. | Prerequisites must be reviewed and marked complete. Each task uses the selected model and tools. This is bounded local task execution; the app does not silently repeat uncertain provider writes or run an unlimited autonomous task queue. |
| Native macOS apps | A selected running app's Accessibility hierarchy, window selection, supported control actions, text entry and reviewed window screenshots. Control identities are checked again before use. | Enable **Desktop** in Capabilities, grant Accessibility, choose an app and select Desktop for the message. Screenshots also need Screen Recording. Every action and screenshot needs native review. There is no global mouse/keyboard injection or unrestricted desktop shell. Protected and security-sensitive apps are excluded. |
| Coding workspace | Selected-folder file explorer/editor, conflict-checked saves, text checkpoints, reviewed rollback, bounded Git changes and a command/task entry that uses the existing Codex sandbox. | Select a project folder. Code execution needs a separately enabled, compatible official Codex runtime for that same folder. The editor does not grant shell or network access. Checkpoints cover captured text files and preserve new files and omitted content during rollback. |
| Connected apps, extensions and skills | Dedicated read-only Slack, Notion, Dropbox and Microsoft 365 connectors; MCP tool discovery with individual tool selection; changed/new tools disabled after refresh; service-specific OAuth for pre-registered public clients; reusable owner-authored instruction skills with revisions and per-message selection. | Dedicated connectors use owner-supplied service tokens and explicit per-message selection; expired tokens need reconnecting. MCP OAuth separately supports refresh and needs a service public/native client registration. Every extension call remains reviewed. Skills do not grant tools, credentials or execution. |
| Voice and audio | Installed system voice/rate/volume selection, endpoint timing, supported on-device language discovery, explicit send-current-utterance, interrupt/rearm, and on-device transcription of a selected audio clip. | Grant Speech Recognition/Microphone as applicable. Voice follows macOS input/output routing, including connected AirPods. On-device recognition must be available for the language. The mic is paused during replies; this is not full-duplex realtime audio, a wake-word listener, voice cloning or cloud speech. |
| Artifacts and knowledge | Document content preview, safe spreadsheet/slide previews, four reusable export templates, explicit scanned-PDF OCR, and existing Office exports, document revisions, local computation and selected-folder analysis through Codex. | Previews show content, not Office pagination fidelity; spreadsheet formulas are displayed and calculated by the exported workbook's application. PDF OCR uses native Quartz/Vision and a selected page set. Arbitrary model HTML/JavaScript is never executed in the conversation. |
| Proactive monitoring | Scheduled read-only jobs can notify every successful run, only when structured source evidence changes, or when a literal text condition becomes present. Observation history records baselines, changes and missing evidence. | Create a schedule with its model and selected read-only apps, then open **Notification rule**. Background runs need the optional LaunchAgent and an awake, online Mac with Keychain access. A change monitor's first successful observation establishes its baseline. |
| Interactive responses | Sortable/filterable tables and comparisons, scored quizzes, and forms that prepare a message for review, in addition to existing charts, calculators, drafts and citations. | Components use fixed schemas and trusted UI handlers. Form answers are not submitted automatically. There is no arbitrary web-app embed or executable model-authored widget. |
| Browser workspace | Up to eight isolated tabs, tab switching/closing, reload/scroll/select, native-picked uploads, reviewed downloads, optional encrypted saved sign-ins and separately enabled same-origin WebSockets. | Run `scripts/setup_browser.sh`, enable Browser and select it per message. APRIL does not read your existing Safari/Chrome profiles. Actions/new origins still require review. Popups and service workers remain blocked; some websites will need manual interaction or will not work. |
| Local production features | Optional authenticated encryption for the full SQLite workspace, encrypted migration recovery copy, diagnostics without conversation content, release checking and optional automatic encrypted project sync while open and idle. | Encryption needs macOS Keychain. Sync needs an owner-selected folder and session passphrase. Release checking does not install code. Signing/notarization requires the owner's Apple credentials and a separately built release; source tests do not establish live macOS integration. |

## Using the additions

### Memory, context and task order

**Memory** manages account-wide approved entries separately from the existing
freeform memory notes in Settings. Turn on automatic suggestions only if you want
APRIL to inspect future user messages for supported preferences. It ignores
assistant replies, file contents, quoted lines, code blocks and obvious secret
or sensitive patterns. This is a conservative extractor, not a guarantee that
every kind of sensitive text can be recognized. You can inspect the exact source
and reject or delete any suggestion.

An approved entry with the same key and different content is a conflict. APRIL
requires explicit replacement and keeps the former entry as superseded until you
delete it. Revision checks prevent an old editor view from overwriting a newer
entry. Deleting a source conversation removes its live reference; an approved
memory remains visible in Memory until you remove it there.

**Context** shows a saved conversation digest and can create or refresh one.
Digests are deterministic extracts with message IDs. They are generated without
an additional model request and do not invent conclusions. When old conversation
messages are omitted to fit the context budget, APRIL saves and includes a
bounded digest. Failed or incomplete assistant responses are not promoted to
completed context.

In **Work items**, use **Prerequisites** to define task order. Unfinished
prerequisites block a dependent task. A model response awaiting review is not
treated as a finished prerequisite. **Run next ready task** chooses the next
eligible task and uses the same reviewed execution flow as the existing Run
button. In Context, **Show recovery plan** identifies saved next steps and any
provider outcomes that need to be checked before another action.

Implementation: [memory.py](memory.py), [workspace.py](workspace.py),
[work_engine.py](work_engine.py),
[memory_work_capabilities.py](memory_work_capabilities.py),
[memory_work_ui.js](memory_work_ui.js).

### Desktop, browser and voice

Native app access is scoped to the owner-selected running process and its
windows. A process restart, sign-out or closing APRIL revokes the grant. Secure
fields are omitted from Accessibility text. Screenshots can still contain
visible private content, so the app asks before capturing a window. Unsupported
controls must be handled by the owner in the app.

Browser sign-in persistence is optional and separate from ordinary browser
profiles. APRIL encrypts its saved cookies and site storage with an
account-bound Keychain key. Restoring sign-ins opens a fresh routed browser
context rather than restoring old tabs before permission checks. **Forget
browser sign-ins** closes the APRIL browser and revokes saved persistence.

File uploads always begin with an owner file picker; the model cannot supply an
arbitrary local path. Downloads remain in the temporary browser session until
the owner chooses a destination. Downloads are not opened or executed.

Voice settings choose an installed system voice and tune the silence interval
used to finish a turn. **Send speech now** ends the current utterance deliberately.
**Interrupt reply** stops the reply and rearms listening. Changing the Mac's audio
device ends the affected session with an actionable error; start voice again
after the route is ready. Selected audio files are transcribed on device and
placed in the composer for review instead of being sent automatically.

Implementation: [desktop_tools.py](desktop_tools.py),
[desktop_capabilities.py](desktop_capabilities.py),
[browser_tools.py](browser_tools.py), [native_voice.py](native_voice.py),
[speech.py](speech.py).

### Extensions, skills and artifacts

Four additional **Connected apps** integrations use fixed provider endpoints.
They are read-only and have no hidden send, edit, delete, or publish capability.
Tokens are entered in a native secure field, verified against that provider's
account endpoint and stored under the verified APRIL account in Keychain. Select
the relevant app for each message; merely connecting it does not add it to every
conversation.

| Connector | Reads implemented | Token/scopes and limits |
| --- | --- | --- |
| Slack | Message search, visible conversation lists, conversation history and thread replies. | Owner-provided user OAuth token (`xoxp-` or `xoxe.xoxp-`). Use `search:read` for search and the appropriate `channels/groups/im/mpim` read/history scopes for the conversations needed. Search returns up to 20 results per page, lists up to 50 conversations and history/replies up to 15 messages. Workspace membership, rate limits and app policy still apply. |
| Notion | Title search over shared pages, page properties and first-level child blocks with explicit continuation. | Owner-provided internal integration token with **Read content**; explicitly share the relevant pages with that integration. Uses API version `2025-09-03`. Search/block reads return up to 50 items. This is not full-text workspace search or implicit recursive crawling. |
| Dropbox | Nonrecursive folder lists, filename search and selected UTF-8 text/source reads pinned to the metadata revision. | Owner-provided scoped access token with `account_info.read`, `files.metadata.read` and `files.content.read`. App Folder access is preferable when it covers the task. Lists/searches return up to 50 entries; selected text files must be at most 256 KiB and returned excerpts are at most 45,000 characters. |
| Microsoft 365 | Delegated `/me` profile, mail search/selected plain-text messages, default-calendar windows, OneDrive folder listings and selected file metadata. | Owner-provided Microsoft Graph delegated access token for `graph.microsoft.com`, with `User.Read` and only the needed `Mail.Read`, `Calendars.Read`, `Files.Read`. Mail pages contain up to 25 items; calendar windows are at most 31 days/50 events; folder lists are at most 50 items. Graph file-content downloads, application permissions and sovereign-cloud endpoints are not implemented. |

These four dedicated manual-token connections **do not refresh tokens**. Reconnect
an expired token. APRIL does not supply a Slack, Notion, Dropbox or Microsoft app
registration, tenant consent or token-issuance service. The separate MCP OAuth
flow below has its own registration and refresh support.

Implementation: [extra_connectors.py](extra_connectors.py),
[connections.py](connections.py).

MCP OAuth supports resource/authorization metadata discovery and a registered
public client using PKCE S256. Register the redirect URI supported by the service
as `http://127.0.0.1:<port>/oauth/callback`; a configured callback port is available
for providers that need an exact registration. Client IDs are entered natively.
Access and refresh tokens stay in the account/server-scoped Keychain entry.

This implementation does not dynamically register clients, accept a confidential
client secret, silently expand scopes or replay an uncertain refresh/tool call.
OAuth endpoints are restricted to public HTTPS on port 443 with validated issuer
and endpoint relationships. Metadata/token requests perform DNS preflight checks
and use normal TLS hostname verification; this is not a pinned-IP network
sandbox. A service that requires another authorization profile needs a dedicated
integration.

Individual MCP tools can be enabled or disabled. Refreshing discovery does not
silently approve a newly added tool or a changed definition. Reusable skills are
owner-written text instructions, selected per message. They cannot install
packages, execute code or widen the selected tool set.

Artifact templates include **Meeting notes**, **Project brief**, **Budget
workbook** and **Project review slides**. Content previews escape untrusted text.
They are useful for checking structure and data; exported page layout, chart
appearance and slide styling can differ. Formula expressions are visible in the
workbook preview and are not evaluated inside the WebView.

For a scanned PDF, import it into File library and explicitly select OCR. OCR
adds page-labelled text to that library entry without changing the original
file. Existing embedded text in a mixed PDF is retained. Recognition errors are
possible and the result is labelled as OCR.

Implementation: [mcp_oauth.py](mcp_oauth.py), [mcp_client.py](mcp_client.py),
[extension_skills.py](extension_skills.py),
[artifact_preview.py](artifact_preview.py),
[rich_components.py](rich_components.py),
[document_index.py](document_index.py).

### Monitoring and sync

Monitoring compares the selected job's bounded, redacted structured read-tool
results. It does not compare freely worded model summaries. This prevents a new
paraphrase alone from triggering a change notification. A changed query, returned
record order or changing source fields can still produce a different observation;
the notification means the captured evidence changed, not that APRIL independently
proved a business condition.

Literal text conditions inspect returned evidence rather than the search-query
arguments. A condition notifies on transition from absent to present. A run with
no usable structured evidence does not invent a change or erase the previous
baseline. Web-only research without captured structured reads cannot establish
this kind of evidence monitor. The schedule's result conversation remains
available for review. macOS decides whether a requested notification is shown.

Automatic encrypted sync uses the already selected sync folder and the current
session passphrase while APRIL is open and idle. It supports selected projects,
preserves existing conflict-copy behavior and does not propagate deletions.
Sign-out/disconnect stops it. An error pauses automatic sync for review. The
external folder provider performs cross-device transport; APRIL does not host a
sync account, public sharing URL or live collaborative editor.

Implementation: [schedules.py](schedules.py), [background.py](background.py),
[production_capabilities.py](production_capabilities.py),
[project_sync.py](project_sync.py).

### Encrypted local history and recovery

History encryption is opt-in. APRIL migrates the SQLite workspace to
AES-256-GCM-authenticated snapshots and keeps the key in macOS Keychain. The
open database and its last confirmed snapshot stay in memory. This covers the
data stored in SQLite, including chats, local library copies, document versions,
memory, work records and checkpoints. Browser sign-in storage has its own
encryption. User-selected exports and unrelated files are outside this vault.

Migration prepares both encrypted copies before activating the vault. A failed
migration keeps the original database authoritative; if cleanup cannot be
guaranteed, database actions stop rather than allowing two histories to diverge.
When an ordinary snapshot write fails before replacement, APRIL restores the last
confirmed local database state. If the on-disk outcome is uncertain, it pauses
database actions and requires reopening and review. An external provider action
can succeed even if saving its local receipt fails, so review the provider before
retrying an uncertain action.

Incomplete streaming text is coalesced to reduce full-database encryption work.
Incoming stream saves checkpoint at a two-second cadence. A final completed,
stopped or failed response, an ordinary database transaction, and normal closing
flush committed changes. There is no extra timer: if streaming stalls between
saves, its last partial text remains buffered until the next event or close.
A crash can therefore lose that buffered incomplete text. Completed responses
are not intentionally deferred.

The `.vault.recovery` file is an encrypted snapshot of the migration point, not
an automatically updated backup of every subsequent message. Keep an encrypted
project export for transfer/recovery on another Mac. The vault's Keychain key is
bound to this profile path; moving just the vault file is not a supported transfer
method. Losing that key makes its ciphertext unreadable. Deleting the old
plaintext database does not rewrite existing system backups or filesystem
snapshots; the status panel reports any old plaintext files it could not remove.

Implementation: [storage_vault.py](storage_vault.py),
[production_capabilities.py](production_capabilities.py), [chat.py](chat.py).

## Selected limits

| Capability | Bound |
| --- | --- |
| Structured memory | 300 entries per account; 2,000 characters per entry; at most six suggestions from one message. |
| Saved conversation digest | Up to 7,000 characters, with source message IDs and role attribution. |
| Work planning | 100 work items per account; up to 20 distinct prerequisites per item. |
| Instruction skills | 100 saved skills; up to six selected per message and 48,000 combined instruction characters. |
| Desktop control | One explicitly selected app; fresh controls expire after 120 seconds. |
| Browser | Eight tabs; uploads up to 25 MiB; downloads saved up to 64 MiB; at most ten tracked downloads per session. |
| Audio-file transcription | Up to 50 MiB and five minutes, using an available on-device recognizer. |
| PDF OCR | Up to 8 MiB and 20 selected pages per operation, plus decompression/text bounds. |
| Interactive components | Tables up to 300 rows/12 columns; quizzes up to 12 questions; forms up to 20 fields. |
| Coding editor | UTF-8 text up to 300 KB per file; bounded tree and checkpoint capture. |
| Encrypted workspace | 256 MiB database snapshot limit; whole-database memory/IO costs apply. |
| Schedules | 50 per account; recurrence at least five minutes; existing 15-minute run deadline. |
| Automatic project sync | Up to ten selected projects, every five minutes to one day, while open and idle. |

## What still requires external setup or is outside this release

- A valid ChatGPT plan authorization and a model allowed by that account remain
  necessary. This client cannot grant higher usage limits or private hosted
  capabilities through the text sign-in flow.
- Images continue to use a separately enabled image API key and separate billing.
  Image availability is not implied by a working ChatGPT text connection.
- Local code execution needs a compatible installed Codex app-server and its
  supported sandbox contract. Tests do not grant that runtime's permissions.
  Network-enabled dependency installation and automatic Git publishing are not
  added to the sandbox; use the existing reviewed provider workflows for
  supported publishing actions.
- Service accounts, OAuth client registrations, provider scopes, tenant/admin
  consent and native macOS privacy permissions must be supplied by the owner.
  Existing sessions or unrelated application credentials are not copied.
- Native full-duplex realtime voice, wake-word listening, arbitrary OS-wide
  control, universal website compatibility, dynamic MCP client registration,
  live multi-user editing, hosted workers and public share hosting are not
  provided by this code.
- A release signed with Developer ID and notarized by Apple requires the owner's
  signing/notarization credentials. The local build, release tooling or a green
  import job does not prove that a distributed binary has been notarized.
- Update checking reports the latest published release. It does not download or
  execute an unreviewed update in the background.

## Verification scope

The automated suite exercises account isolation, validation, memory review and
conflicts, dependency cycles/readiness, source-change detection, recovery
semantics, encryption tamper/failure handling, fixed response schemas, protocol
adapters and UI behavior with fakes. Browser UI tests use local fixture pages;
provider calls and native macOS adapters are not exercised with real accounts in
those tests.

Live ChatGPT inference, macOS Accessibility/Screen Recording, microphone and
device routing, Apple OCR/transcription, third-party OAuth registrations,
provider-specific permissions, Codex sandbox behavior, LaunchAgent execution and
signed distribution each still need an actual environment run before claiming
live verification. The release report should state the exact tests and CI jobs
that ran for its commit.
