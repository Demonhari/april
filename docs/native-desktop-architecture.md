# APRIL Native Desktop Architecture

**Active installed Mac path:** `apps.macos_preview.launch` calls
`apps.desktop.native_app.launch_native()`. No mobile client, permanent local
HTTP listener, Uvicorn daemon or separate model-server process is launched.

```mermaid
flowchart TD
    UI[APRIL.app local WebView] --> BR[Typed pywebview JS/Python bridge]
    BR --> CORE[Embedded Core application + permission engine]
    CORE --> RUNTIME[Embedded hosted Runtime adapter]
    CORE --> MEMORY[(SQLite + lexical/vector index)]
    CORE --> TOOLS[Sandboxed local tool + job workers]
    CORE --> KEYCHAIN[macOS Keychain]
    RUNTIME --> PROVIDERS[Authorized Claude / OpenAI providers]
    CORE --> WORK[Hosted TRI-TRIAG task runner]
    WORK --> PROVIDERS
```

## What runs, and what does not

- The installed application renders `apps/desktop/web/index.html` and its
  fixed CSS/JavaScript manifest from a **single in-memory HTML document**
  supplied to the native WebView. `apps/desktop/web_assets.py` validates all
  packaged assets, embeds them in their original order, and limits network
  resource loads. No `file://` URL or localhost static server is needed;
  this avoids macOS WKWebView's local-file resource restrictions.
- The Mac bundle build runs that same asset assembly before installing. Missing,
  symlinked, or extra/unapproved scripts fail closed instead of yielding an
  apparently successful installation and a blank desktop window.
- The native JS bridge exposes bounded Core requests and chat stream control.
  The API token remains in Python; it is never returned via `get_token` or
  placed in the window URL. Any unknown external URL/HTTP destination is rejected.
- Existing Core route definitions and April Runtime are **embedded in-process**
  using `httpx.ASGITransport` as a transitional compatibility layer. FastAPI
  is therefore still a Python dependency for the embedded router, **not a
  listening server**. Domain handlers can gradually replace these routes with
  direct Python calls without changing the desktop UI again.
- Personal Mac users can explicitly select a verified Claude Code CLI subscription
  for ordinary chat instead of the Claude API. The Mac-only selector is stored
  locally, never enables itself from model output, checks official CLI sign-in
  and fails closed rather than falling back to paid APIs. Coding agent requests
  in this mode require an available, verified Codex CLI subscription. Subscription
  limits and optional Terminal bridge availability still apply.
- Only the permissioned tool/job workers may be independent local processes.
  Native startup does not start an inference child process or download models.
  Provider inference remains hosted-only; paid lanes require explicit consent
  and enforced spend caps.
- A **temporary** owner-only OAuth callback listener may bind to
  `127.0.0.1:<configured API port>` when the user explicitly starts ChatGPT
  sign-in. It accepts only `GET /auth/callback`, forwards to the state/PKCE-
  validated Core handler, closes after a callback, and times out after five
  minutes. It is not a general API endpoint.
- The desktop uses existing approval cards and deterministic tool policy.
  Generated code proposals do not automatically modify files or commit to Git.
- The existing private phone gateway, device workers and browser desktop path
  are legacy compatibility code. They are **not** started or bundled by the
  installed native Mac preview. Delete them only after independent migration
  and regression review.

## Data and updates

The installed application uses the same private APRIL home:
`~/Library/Application Support/APRIL/personal-preview`. Existing SQLite
records, credentials, custom settings and audit history are preserved. The
single-owner lock continues to prevent running/updating two installed copies.

`./install.sh` builds the personal-Mac DMG. `./update.sh` fast-forwards
the checkout and rebuilds/installs the app. Signing, notarization and real
microphone/provider sign-in still require Mac/operator acceptance.

## Current bridge compatibility limits

- `/capabilities`, conversations, approvals, projects, work, connections,
  usage, chat and remaining legacy Core endpoints keep their existing response
  shapes. The UI's Core client routes requests through the native bridge.
- `GET /events` uses polling in the native app, not a permanent SSE channel.
  The native bridge explicitly advertises `features.events=false`.
- HTTPX's in-process ASGI transport buffers streaming responses. Chat event
  framing is retained, but native chat currently delivers buffered chunks
  when the provider finishes; it does not claim true upstream token streaming.
- Voice capture stays in the Mac WebView. Optional Cloudflare STT uses the
  embedded Core route; hosted TTS is not currently configured.
- **Read replies aloud** in the installed Mac app uses the owner's selected
  local macOS system voice. The native bridge pins `say` playback to the actual
  selected CoreAudio output, refuses un-enrolled Bluetooth outputs, permits
  user cancellation and never sends reply text to a speech provider. The
  existing AirPods-only hands-free route remains separate.
- The standalone CLI, legacy dev browser and old API tests still use the
  existing server launcher. The installed native application does not.

## Optional AirPods-only automatic voice

The native bridge supports opt-in CoreAudio UID enrollment, a per-device
female macOS speech greeting, and gated hands-free capture after the active
Bluetooth audio input/output matches the owner-enrolled pair. It does not
assume a public in-ear sensor or send silent/idle microphone audio to AI.
See [AirPods automatic voice](airpods-auto-voice.md). The owner's original
**FRIDAY-inspired Irish** system-voice preset is shared across AirPods greetings,
spoken replies and the non-Bluetooth Mac wake greeting. The selected preset is
stored under `personal-preview/data/system_voice.json` with owner-only access,
never the actor's recorded speech or an auto-downloaded speech model. Test with
**Settings → Voice → Greet and start voice now**. This requires real-Mac
acceptance and a configured hosted STT provider for conversations.

## Verification

```bash
python -m pytest tests/test_native_desktop.py tests/test_native_desktop_assets.py tests/test_macos_preview.py -q
node tests/js/native_desktop.test.cjs
node tests/js/assistant_shell.test.cjs
python -m pytest -q
# On the target Mac, manually verify packaged startup and provider connections:
./install.sh --install
```

Future cleanup: split domain operations out of HTTP route functions, replace
the compatibility ASGI dispatcher with those typed methods, and remove FastAPI
and Uvicorn from the native app's dependency graph only after parity is proven.
