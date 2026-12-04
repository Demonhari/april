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
uses the native Save dialog and explicit overwrite confirmation. Spreadsheets
store strings as literal values, never formulas. These are basic local file
formats, not an arbitrary code interpreter. The model may use the bounded
calculator and descriptive-statistics tools without shell access. Read aloud
uses the Mac system voice; system dictation can be used in the composer.
There is no live voice conversation or microphone recording.

## Connected apps (1.2)

Open Connected apps to authorize GitHub (fine-grained PAT) or Render (API key)
using a native secure field. Gmail, Google Drive and Google Calendar use
a separately registered Google Desktop OAuth client JSON; enable each Google API,
configure consent/test users, and select the file when connecting. Tokens and
refresh credentials are stored in a separate Keychain service keyed by APRIL's
verified account subject. Disconnect removes local credentials; revoke provider
grants in provider settings if desired.

Select one connected app in the toolbar for the turn. The selected GPT model can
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
APRIL can propose replacement content for up to five existing ordinary text
files. Review exact diff reads the real base branch and files and computes the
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

## Development

    ./verify.sh

The offline tests exercise history isolation, safe Markdown, model discovery,
stream completion/failure and OAuth state/consent. A real browser sign-in,
inference, stop behavior and macOS app build must also be verified on the
owner's Mac; passing offline tests is not proof of a working live account.

Voice, agents, coding, worktrees, workflow builders, self-healing, local models,
write tools, private connectors and memory beyond conversation history are intentionally absent.
Keep additional capabilities small and introduce them one at a time.
