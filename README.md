# APRIL — fresh start

A small, personal, Mac-native ChatGPT-style text chat app. This replaces the old
assistant architecture on main. The complete previous implementation remains
on archive/april-legacy (b994cb03b3402e49474ecfe4b7e51ecbab60e4bf).

## Run on your Mac

Use macOS and Python 3.11–3.13 (including Intel Macs). The launcher finds a
compatible interpreter even when Conda's base environment uses a different
version. Set APRIL_PYTHON to a specific interpreter if needed. From the repository:

    git switch main
    git pull --ff-only origin main
    ./run.sh

To build a standalone macOS application:

    ./install.sh
    open .april-build/dist/APRIL.app

./update.sh rebuilds the app from the current checkout. Quit the app first.
The build is unsigned and built locally for your Mac architecture. It does not
replace an existing installed APRIL.app or touch its data. For the initial
release, use run.sh to test the source before building the app.

## What is here

- Continue with ChatGPT: official browser OAuth authorization with PKCE,
  verified identity and explicit plan-usage consent.
- Account-specific model discovery and streamed text through OpenAI's public
  Responses API, with local conversation context.
- New, search, rename and delete chats; stop, retry, copy and Markdown rendering.
- A local WebView, SQLite history and macOS Keychain. No permanent server.
- Read-only public GitHub inspection from ordinary chat, including APRIL's
  own repository. The model can list directories, read UTF-8 committed files
  and inspect recent commits through GitHub's anonymous public API. No private
  repos, Git credentials, shell execution or writes. Public file excerpts are
  sent to the selected model when it calls this tool or you explicitly ask to
  inspect a named repository. Explicit inspection reads the public root and
  README and a bounded set of source files at a pinned commit before inference.
  Broad repository overviews include verified default branch, up to six recent
  commits, branch listing and reported GitHub Actions status when available.
  Replies use natural conversational guidance and compact clickable sources.
  Unavailable metadata is labeled rather than guessed; anonymous access is
  read-only, even if the owner has write access in other apps.
  Markdown is rendered while streaming; HTTPS links open in the system browser
  only after a click, not inside the privileged WebView. Tables scroll without
  crushing short filename columns. Safe, limited Mermaid TD/TB flowcharts
  render as static diagrams; unsupported syntax stays a code block.
- Native macOS clipboard: select text and press Cmd+C, use Copy for a reply,
  or Copy code for an individual code block. Clipboard contents are never read.
  GitHub rate limits apply; no repository data is read for ordinary chat.
- No API-key fallback, CLI fallback, model downloads or paid API key billing. Your ChatGPT plan and its limits govern eligible requests.

Sign in requires an eligible ChatGPT account and grant of plan usage. This
is not the ChatGPT service itself: it does not import ChatGPT conversations,
memory, projects, tools or model entitlements. It has no account sync.
See https://developers.openai.com/siwc/quickstart and
https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference.

Data is kept separately under ~/Library/Application Support/APRIL Chat.
The new Keychain service is local.april.chat.oauth; legacy data, Keychain
entries and installed apps are not migrated or deleted. Local chat history
is separated by verified account subject. Chat text is sent to OpenAI when
you submit a turn; the app uses store=false. Local SQLite is owner-private,
not independently encrypted. Sign out removes the local connection, not chats.
Manage or revoke the external grant and usage in ChatGPT settings.

## Conversation workspace (1.1)

Full message-content search, archive/restore, conversation branching and
edit-as-branch, named projects with instructions, account-private custom
instructions and memory notes, opt-in lexical recall of previous user messages,
system/light/dark themes and temporary in-memory chats are available.
Older turns are bounded for long conversations; this is not semantic compaction.

Use the plus button to select images, PDFs, Office documents, spreadsheets,
text/code files and ZIP archives. Images and supported documents are sent
inline to the authorized Responses endpoint; text and ZIP excerpts are bounded.
ZIPs are never extracted. Attachments are stored locally with ordinary chats;
temporary attachments are held in memory. Model support is required.
The Web search checkbox requests the hosted web-search tool only when selected;
model/account policy may reject it. Thinking effort is optional. No paid fallback.
Provider-returned web citation URLs are displayed in a source list.

## Rich answers and file creation

APRIL supports syntax-highlighted code, bounded MathML, static diagrams,
data charts with a view-data toggle, summary cards, editable drafts and
structured file proposals. Save reply exports plain text, Markdown, DOCX or
PDF; requested structured artifacts can create XLSX and PPTX too. Every write
uses the native Save dialog and explicit overwrite confirmation. Spreadsheets store ordinary strings as literal values; typed same-sheet aggregate formulas referring only to earlier rows are supported. These are basic local file
formats, not an arbitrary code interpreter. The model may use the bounded
calculator and descriptive-statistics tools without shell access. Read aloud
uses the Mac system voice; system dictation can be used in the composer.
There is no live voice conversation or microphone recording. A per-session Speak replies toggle reads completed answers with the Mac system voice.

## Connected apps (1.2)

Open Connected apps to authorize GitHub (fine-grained PAT) or Render (API key)
using a native secure field. Gmail, Google Drive and Google Calendar use
a separately registered Google Desktop OAuth client JSON; enable each Google API,
configure consent/test users, and select the file when connecting. Tokens and
refresh credentials are stored in a separate Keychain service keyed by APRIL's
verified account subject. Disconnect removes local credentials; revoke provider
grants in provider settings if desired.

Select one connected app or all connected apps in the toolbar for the turn. The selected GPT model can
request its bounded read-only tools. Retrieved private data goes to the model
and answers may be saved in local history; do not select a connector unless
you want that. GitHub can list authorized repositories and inspect private ones
if scoped permission exists. Render can list services, events and recent logs;
log redaction is best effort. Gmail supports search and individual plain-text
message reads, Drive filename search and text/Docs/first-sheet CSV reads, and
Calendar primary-calendar event reads. None of the read tools sends email,
deploys services or changes calendars. GitHub edits use a separate review flow. Provider quotas
and model function-tool selection still apply. Live credentials are not included.

## Reviewed changes and local reminders (1.3)

With a fine-grained GitHub token granting Contents write on the chosen repo,
APRIL can propose replacement content or explicitly marked new ordinary text files, up to ten files per review. Review exact diff reads the real base branch and files and computes the
diff locally. The owner must approve the immutable, one-time proposal and a
native confirmation. Publication creates a fresh april/review-* branch with a
commit; it never updates main, merges, force-pushes, deletes files, executes
code or claims tests passed. The base must still match the reviewed commit.
Use repository CI and merge the branch yourself if appropriate.

Share exports or copies the current conversation locally, not to a public URL.
Reminders are owner-scoped and appear due while APRIL is open or when reopened;
there is no always-on scheduler. Calculator blocks evaluate bounded arithmetic.
No live voice, external-write tools (except reviewed GitHub branch creation),
arbitrary code execution, native computer use or hosted image generation.

## Local work and reusable context (1.4)

- Chat, Work, Code and Research experiences: extended modes allow up to 24 bounded
  local tool calls over 12 rounds. Research requests hosted web search explicitly;
  availability depends on the selected account/model. Work and Code are not
  general-purpose agents or execution sandboxes.
- Work items persist locally with queued/running/complete/failed/stopped states,
  a linked conversation and explicit Run/Resume. An interrupted task becomes
  stopped on restart; no job runs while APRIL is closed. Running uses the selected
  model and explicitly selected connectors.
- Account-private file library: import prepared copies using the native file
  picker, attach them again deliberately, or remove library copies without
  touching source files or prior messages. Maximum 100 copies / 64 MiB per
  account; attachment limits still apply. Text and ZIP imports store bounded
  excerpts rather than complete original bytes.
- Remember saves an exact user-selected short message to editable local memory
  notes with native confirmation. Opt-in same-project recall uses weighted
  keyword matching, not embeddings; long conversations retain bounded exact
  excerpts instead of silently dropping all older text.
- Daily/weekly reminders advance by fixed 24-hour/7-day intervals when marked
  done; they are shown only while the app is open or upon reopening.
- Interactive native macOS region capture attaches a PNG only after explicit
  confirmation and user selection. It requires system permission and image
  model support; no continuous screen capture, computer control or upload until
  the user submits a turn.
- Safe local paired-series comparison, interactive session-local checklists,
  typed aggregate XLSX formulas, and reviewed new-file proposals. Existing
  string cells never become formulas; GitHub publishes only fresh review branches.

Official Sign in with ChatGPT does not provide all ChatGPT product features:
https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations.
Live audio, hosted image generation/editing, arbitrary Python or shell
execution, computer/browser control, hosted file search/MCP, always-on
automation and cloud sharing are not implemented. No alternate API billing
or credential scraping has been introduced.

## Development

    ./verify.sh

The offline tests exercise history isolation, safe Markdown, model discovery,
stream completion/failure and OAuth state/consent. A real browser sign-in,
inference, stop behavior and macOS app build must also be verified on the
owner's Mac; passing offline tests is not proof of a working live account.

Keep future capabilities modular, bounded and explicit about provider support.
Live authenticated inference, the macOS native UI and system permission flows
must be verified on the owner's Mac.


## APRIL 1.5 — reviewed actions, local workspace and data analysis

- **Folder** captures a bounded read-only snapshot of a selected folder (up to
  100 supported text files, 1.5 MB, bounded depth and entries). The model can
  list, search and read relative paths and line intervals on the next submitted
  turn, including Work and Code. The snapshot is not persisted or reopened
  automatically. Hidden paths, symlinks and common credential filenames are
  excluded; this is not a complete secret scanner. Choose only folders safe
  to share with your selected model. No filesystem writes or command execution.
- **Connected apps → Enable reviewed actions** requests separate Google write
  scopes or explicit local authorization for GitHub/Render. Existing
  connections stay read-only for these actions until reauthorized. The model
  can propose a data-only action for a selected app. Review exact JSON, approve
  and confirm natively. Supported actions: plain-text Gmail send; personal
  primary-calendar event creation without invitations; create a Google Doc
  from text; deploy a pinned Render commit; create a GitHub pull request with
  checked head/base refs; merge an open PR with the reviewed head SHA.
  Provider permissions and branch rules still apply. The one-use, account-bound
  review expires; writes are never automatically retried. A deployment receipt
  confirms creation, not success. Check the provider before repeating an action
  whose outcome could not be verified.
- Local tools analyze bounded CSV columns, count missing/nonnumeric cells,
  and fit least-squares regression with explicit prediction positions.
  Opt-in project recall now ranks Unicode tokens, titles and exact phrases.
- GitHub edit proposals still publish only fresh review branches. PR creation
  and merge are separate reviewed actions; APRIL never force-pushes. Hosted image
  generation, Code Interpreter, audio input and other unsupported tools are not
  supplied by ChatGPT plan usage. Live voice, unrestricted computer/browser use,
  Codex execution, always-on scheduling, cloud sharing and sync remain separate
  work. No alternative billing, credential scraping or arbitrary commands.

Run ./verify.sh before building with ./update.sh. Test native dialogs and
reconnect each desired provider with the required scopes on the owner's Mac.

## APRIL 1.6 — stronger local retrieval and bounded work

- Opt-in same-project recall ranks overlapping passages by normalized terms,
  rarity and title evidence, returning matching excerpts even near the end of
  long messages. This remains lexical retrieval, not semantic embeddings or
  automatic memory formation. Other accounts, archived chats, temporary chats
  and other projects remain excluded.
- File library search matches filenames and stored plain-text excerpts locally;
  search does not transmit file contents or attach files automatically.
- Reusable assistant starting templates for software engineering, research,
  writing and data analysis are editable project instructions, not hosted GPTs.
- Work and Research include explicit verification guidance, per-round progress,
  and per-turn reuse of identical successful read-only tool results. This is
  still a bounded tool loop, not a general-purpose execution agent.
- The grouped CSV tool returns per-group counts, totals, medians and quartiles.
  Structured Excel exports optionally add a native bar or line chart with
  validated category and numeric value columns.
- Hosted image generation/editing, audio/transcription, Code Interpreter,
  cloud sync/sharing, MCP, native computer control, Codex app-server and
  always-on automation are **not** implemented. The documented Sign in with
  ChatGPT route does not grant the hosted tools. The existing no-arbitrary-
  execution and explicit-review restrictions are unchanged. No paid API key
  or alternate credential source was introduced.

Run `./verify.sh` before `./update.sh`. Test native UI and live authorized
inference on the owner's Mac; offline CI is not live verification.
