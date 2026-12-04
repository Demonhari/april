# APRIL — personal macOS work assistant

APRIL combines ChatGPT sign-in and local conversation history with repository
investigation, connected apps, persistent writing, research, and explicitly
enabled local execution. It runs on Intel and Apple Silicon Macs. SQLite stays
the local source of truth; credentials stay in macOS Keychain.

This update adds the missing work layers without changing the text sign-in
route. Some capabilities need an optional runtime, a macOS permission, or a
separate service connection. APRIL does not inherit every hosted ChatGPT feature
or import ChatGPT conversations, memory, projects, or entitlements.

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
are local and ad-hoc signed, not notarized. They do not overwrite a separately
installed APRIL.app or migrate/delete its data. The archived previous
architecture remains on archive/april-legacy.

## What changed

| Area | Current implementation |
| --- | --- |
| Repository investigation | Pinned nested traversal, literal source search, continuing file ranges, issues, PR conversations/reviews, changed-file patches, branches and CI evidence |
| Work and research | Adaptive tool rounds, independent read-only research workers, source/domain controls, saved checkpoints, execution evidence and action receipts |
| Local execution | Optional official Codex app-server in an explicitly selected folder, with command/change review, thread resume, cancellation and steering |
| Writing | Saved drafts, revision history, conflict checks, selected-passage revision and restore |
| File creation/editing | DOCX/PDF tables and selected images, multiple XLSX worksheets and charts, varied PPTX layouts and notes, reviewed edits to existing Office files |
| Knowledge | Local PDF/Office text indexing, image OCR when Apple Vision is available, opt-in project-file retrieval and optional on-device semantic recall |
| Voice | Explicit on-device speech sessions, silence endpointing, system-voice replies, interrupt and stop |
| Browser | Optional isolated visible Chromium session, page/screenshot evidence, reviewed control interaction and approved localhost previews |
| Images | Optional separately connected Images API generation/editing, with native billing approval for each request |
| Extensions | Explicit Streamable HTTP MCP endpoints, per-turn selection and native approval for each tool invocation |
| Scheduled work | Durable read-only schedules while open; optional per-user macOS background agent while closed |
| Sharing and sync | Encrypted project bundles and manually synchronized encrypted snapshots in a chosen folder, with preserved conflicts |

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
file copies are account scoped, but the local SQLite database is not separately
encrypted. Temporary conversations and their documents/evidence stay in memory.
Explicitly exported files and changes made in a user-selected execution folder
remain on disk even when a conversation is temporary.

OAuth credentials use local.april.chat.oauth. Other providers, optional image
credentials and extension credentials use separate, account-scoped Keychain
entries. Tokens do not enter the WebView or model prompts. Sign out disconnects
the account without deleting history. Provider grants can be revoked through
each provider's settings.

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
ignoring an unsupported field is not treated as isolation. This update was
verified with mocked protocol traffic, not authenticated Codex inference or a
live macOS sandbox run. The runtime available in the development environment
was older than this required protocol.

## Documents, artifacts and project knowledge

Save a draft into Documents to keep a revision history. Save and restore check
the expected revision, so a stale editor cannot silently replace a newer draft.
Select a passage and request a revision; the model returns a proposal for review
before it becomes the next saved revision.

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

The local file library indexes bounded text from PDFs and Office files. PDF text
extraction is not scanned-PDF OCR. Selected ordinary images can use Apple Vision
OCR locally when available. Unsafe archives and malformed/oversized content are
rejected or reported as unavailable instead of being treated as indexed.

Link selected library files to a project and enable project retrieval to send
relevant passages with that project's submitted turns. This is opt-in and
account/project scoped. Conversation recall can include prior user messages and
assistant findings, with role and message provenance; prior assistant text is
explicitly unverified historical context. Optional semantic reranking uses
installed macOS Natural Language sentence embeddings. Unsupported languages or
frameworks fall back visibly to keyword retrieval; no embedding model is
silently downloaded.

## Voice and browser

Start Voice to authorize an on-device speech session. The Mac must support
on-device recognition for the selected locale. Audio is not sent for cloud
transcription. After a pause, the transcript is submitted to the selected model
and apps, the microphone pauses, and the reply uses the system voice. Interrupt
stops the response/playback and returns to listening; Stop ends the session.
Permission denial and unavailable on-device languages are reported without a
cloud fallback. Native microphone and speech permissions must be tested on the
owner's Mac; the local app bundle contains the required usage descriptions.

To install the optional browser binary:

    ./scripts/setup_browser.sh

Then enable Browser in Capabilities and select it in Turn options. APRIL opens a
separate visible, session-only Chromium context; sign into sites there yourself.
It can read bounded page text, capture a viewport and interact with current
control IDs after native review. Password, OTP, card and token fields are
excluded. New sites require approval; every click and typed entry is separately
reviewed. Browser content remains untrusted model input.

Optional local previews require approval for the exact loopback origin and a
port above 1023, with an already-running development server. Network requests,
redirects and subresources are guarded; service workers, WebSockets and
unsolicited popups are blocked. Public pages cannot access local resources.
These restrictions may prevent some sites from working. This is browser
interaction, not general macOS desktop control.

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
Bearer authentication is supported through the native secure field. Automatic
MCP OAuth, stdio servers, arbitrary command launching, hosted tool search and
unsolicited server sampling/elicitation are not provided.

## Connected apps and reviewed actions

Connected apps supports GitHub, Render, Gmail, Drive/Sheets and Calendar.
GitHub/Render credentials are entered in a native secure field. Google requires
a separately registered Desktop OAuth client with the relevant APIs enabled;
choose its client JSON in the native picker. Select one app or all desired
connected apps for the current request.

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
another service and use the same passphrase. **Sync runs when you click Sync.**
APRIL exchanges encrypted project snapshots, appends compatible history and
preserves divergent conversations/documents/instructions as conflicts rather
than overwriting them. Unchanged snapshots are not republished. This does not
provide public share URLs, live coediting, automatic deletion propagation or
closed-app synchronization. The passphrase remains only in memory for the
current app session.

## Verification and limits

    ./verify.sh

The offline suite covers account isolation, OAuth consent/state, stream failure,
repository evidence, connector routing, immutable reviews, documents, indexing,
artifacts, execution protocol/permissions, speech interruption, browser guards,
MCP/image transport, work receipts, schedules, sync and bridge integration.
Tests use controlled fake credentials/transports and do not incur provider
billing. CI runs Python compilation, shell syntax checks and the suite.

A real Mac must still verify browser sign-in, authenticated inference, Keychain
prompts, microphone/embedding/OCR availability, sandbox enforcement, optional
browser operation, LaunchAgent execution and a locally built app. Passing
mocked tests is not proof of live provider or macOS compatibility. No hosted
ChatGPT feature parity, universal Office round-trip fidelity, native desktop
control or always-on cloud worker is claimed.

Official service boundaries:

- [Sign in with ChatGPT](https://developers.openai.com/siwc/quickstart)
- [Supported models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Codex app-server](https://developers.openai.com/codex/app-server/)
- [Images API](https://developers.openai.com/api/docs/guides/image-generation)
- [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
