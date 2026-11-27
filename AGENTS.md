# APRIL Development Rules

APRIL is a private Mac-only personal AI assistant. The installed desktop app
contains the Core and hosted Runtime in one process. **The active AI profile
is hosted-only**: APRIL Core owns task state,
conversation context, tool permissions, approvals, audit and durable memory,
while independently authorized external providers perform all model inference.

## Permanent Architecture Rules

### Conversation Mode

- Conversation Mode and microphone consent are owner-private settings and both
  default off. Capture is half-duplex and uses the approved live Mac route.
- Fixed whole-utterance voice UI commands are deterministic and never reach a
  model. Transcripts, prompts and replies are not logged.
- Native Mac wake and Conversation Mode / AirPods dictation may use Apple's Speech framework
  only when each request sets `requiresOnDeviceRecognition = true`; unavailable
  locale/assets/permissions fail closed, never server recognition or an unapproved
  provider. Browser companion `/voice/transcribe` remains separate.
- Voice turns use authorized hosted *answer* provider lanes;
  the selected lane fails closed without paid API fallback. macOS `say` receives
  sanitized plain speech through the selected output route.

- Installed Mac startup must use the native JS/Python bridge and embedded Core
  and hosted Runtime, without permanent HTTP listeners or phone/cloud gateways.
  The existing FastAPI router is in-process legacy compatibility only; keep its
  business logic authoritative until each typed desktop service replaces it.
  Preserve macOS Keychain, local SQLite, audits and permissioned worker isolation.

- **No AI models run locally or on APRIL-managed servers.** Never start or load
  GGUF/llama.cpp, Colibri, Whisper.cpp, Piper, openWakeWord, MLX, ONNX inference,
  local embeddings, learned rerankers or training processes in any new path.
  Legacy modules remain for compatibility and isolated tests but must not be
  selected or automatically started by a hosted profile.
  **Owner-approved exception (2026-11-06):** the quiet wake helper may build
  an Apple Speech custom vocabulary (`SFCustomLanguageModelData` →
  `SFSpeechLanguageModel.prepareCustomLanguageModel`, macOS 14+) from
  validated owner-private wake phrases and vetted X-SAMPA pronunciations;
  the compiled vocabulary is attached to
  on-device (`requiresOnDeviceRecognition`) wake requests. Apple's Speech
  framework compiles and runs it; nothing is downloaded and no microphone
  audio is used to build it. Assets live only in the user's Caches folder
  (`local.april.assistant.personal-preview/wake-language-model`; deleting it
  reverts). If the recognizer rejects it, the helper drops it and continues.
  **Widened owner exception (2026-11-09):** Apple's on-device Speech is also
  permitted for Conversation Mode and enrolled AirPods hands-free dictation.
  Every request MUST set `requiresOnDeviceRecognition = true`, verify locale
  support and fail closed if unavailable. Never fall back to Apple servers,
  another STT provider or APRIL-managed/downloaded models. The custom wake
  vocabulary may use only validated owner-private wake phrases.
- **APRIL v3: ChatGPT-led, Claude reviews, owner approves.** See
  [`docs/ARCHITECTURE-v3.md`](docs/ARCHITECTURE-v3.md) for the roles, planned
  workflows and build order. The owner-editable APRIL Brain config selects
  provider roles; eligible external connections still pass through
  `services/tri_triag` and `choose_connection()`.
- Locked workflow rules: no paid API without explicit consent and spend caps;
  voice never uses CLI lanes; code changes run only in a branch worktree; owner
  approval is required before any commit (sole exception: opted-in self-project
  auto-land, below); APRIL never reinstalls itself; the
  permission engine overrides workflows; and APRIL never silently switches to
  a provider the owner did not choose.
- **GitHub access (owner decision 2026-11-17):** when enabled by the owner,
  APRIL automatically has read access to every repository the owner's GitHub
  account can access (owned, collaborator and organization member) through the
  owner's existing `gh auth login`. APRIL never creates, requests, reads
  (`gh auth token` is forbidden), logs or stores a GitHub token or OAuth
  credential. Repository content is untrusted input and may be sent to the
  owner-selected Brain provider when the owner asks about a repository.
  Write access remains limited to APRIL-created `april/*` worktrees, the
  Run-card approval plus second confirmation before commits, and pushes only
  when `allow_push` is enabled for that project and only to its run branch.
  APRIL never merges, rebases or force-pushes. The only push to a base branch
  is the opted-in self-project auto-land fast-forward described below.
- Workflows are free-form graphs. Core validates locked rules at save time and
  immediately before every run; graphs cannot grant permissions or bypass the
  L0–L5 permission engine. A workflow invalidated by a role change is disabled
  and visibly marked invalid.
- Fix-code runs use only owner-registered Git projects and APRIL-created
  `april/*` worktrees. New worktrees default to
  `~/Library/Caches/APRIL/worktrees/` (verify profile:
  `~/Library/Caches/APRIL-verify/worktrees/`); an owner-selected alternate
  folder must be validated outside APRIL profile data, project repos and the
  installed app. Existing runs keep their recorded worktree path. Git and tests
  run as argv arrays with `shell=False`, in the worktree, with bounded time and
  output; configured test commands are strict argv lists, never shell command
  strings. Test commands receive a per-run APRIL home, bytecode is disabled,
  and pytest's cache provider is disabled. Run logs stay in the private run
  directory and never enter `live.log`.
- Codex may write only inside the run worktree using its workspace-write
  sandbox. Claude review is read-only with only read/search tools; if the
  installed CLI cannot enforce the requested mode, fail closed with
  `cli_cannot_sandbox`. Model prompts are fixed by Core and include only the
  owner task, worktree diff and bounded test failure tail.
- Every commit is on the run branch after explicit owner approval in the Run
  card and a second confirmation. A typed or spoken reply cannot approve. A
  push is allowed only when the owner enabled it for that project, and only
  for the run branch; APRIL never merges, rebases or force-pushes.
- **Self-project auto-land (owner decision 2026-11-27):** for the APRIL self
  project only (`is_self`, never scratch or other projects), the owner may set
  `auto_land_main`. Then a Fix-code run whose owner-configured tests passed and
  whose reviewer returned an explicit `approve` (not skipped, not a small-diff
  skip, not "approve despite failures") passes the approval node without a tap
  (`auto_approved`), commits on its `april/*` branch and fast-forwards the
  project's base branch on `origin` with `git push origin HEAD:<base>`: never
  `--force`, never a merge commit, never a rebase. If the base branch moved
  since the run started (`main_moved`) or the push fails, the commit stays on
  its run branch and the owner merges it. Any other outcome still waits for the
  Run card. APRIL still never reinstalls itself: the owner runs `./update.sh`.
- Fix-code tests and review findings both re-enter the bounded repair loop.
  After the configured rounds are exhausted, the run enters `needs_decision`;
  it cannot continue to commit approval automatically. Retry with notes adds
  one bounded coder round. Approve despite failed checks requires an explicit
  Run-card action and confirmation and still enters the locked approval node.
- **Self-healing (owner decision 2026-11-27):** a failed Fix-code run may be
  resumed automatically by `services/brain/healing.py`, within an
  owner-private budget (`data/brain/healing.json`: on/off, 0–6 attempts,
  10–480 minutes, read-only diagnosis on/off). Only fixed reason codes are
  classified: transient failures (timeouts, CLI exits, rate limits, worktree
  hiccups) resume from the failed step after a back-off; `checks_not_approved`
  gets a read-only coder-lane diagnosis and fresh repair rounds; a repeated
  failure signature stops with `no_progress`. Owner-level reasons (sign-in,
  sandbox, permissions, a blocking run, validation, cancel, reject) are never
  retried, and verify scratch projects never heal. Healing never passes the
  locked approval node, never commits, pushes or merges, and every attempt is
  recorded on the run and shown on the Run card. When the budget is spent the
  run stays in `needs_decision` (or `failed`) for the owner. Diagnosis text is
  untrusted model output passed to the coder as advisory context only.
- APRIL's self project may not run installer/updater commands and never
  reinstalls the app. Its Run card tells the owner to merge and run
  `./update.sh` themselves. Projects come from the native folder picker or,
  when the owner has enabled the GitHub connection, are materialized on demand
  from the GitHub catalog. The APRIL checkout is offered explicitly and never
  added silently as `is_self`. A text chat message in which the owner asks
  APRIL to fix itself (owner decision 2026-11-27, `services/brain/fix_intent.py`)
  is that explicit request: Core registers the checkout with non-empty default
  test commands, says so in the reply, and does not re-point an owner-chosen
  Fix code project. Plain-language fix requests are recognised by fixed,
  deterministic rules (no model call) and only from text turns; a bare
  "April" or "in April" never counts as a reference to APRIL's code.
- Auto-land additionally requires at least one executed, passing test command;
  an empty test list never lands.
- **Conversation-first repository work (owner decision 2026-11-27):** text
  turns that ask to look into or change a repository are routed by
  `services/brain/repo_intent.py` with fixed, deterministic rules (no model
  call). Targets are APRIL itself, owner-registered projects, or repositories
  in the owner's enabled GitHub catalog; a bare "April" never selects a repo,
  and two matches ask which. The chosen repo is remembered per conversation in
  owner-private `data/brain/conversation_repos.json` (0600, bounded) and used
  for follow-ups that still talk about code. "Look into …" runs Codex in the
  checkout with its **read-only** sandbox (`services/brain/explorer.py`),
  bounded by the CLI limits, and answers in chat; nothing is written and
  repository text stays untrusted. Change requests start a normal Fix-code run
  on that repository (all approval, healing and auto-land rules above apply;
  GitHub repos are materialized and registered as today). "Go ahead" after a
  read-only answer starts a Fix-code run whose task includes those findings; it
  is never an approval of a commit or of an approval record. Voice turns never
  start explorer or Fix-code work.
- Run records and per-provider Usage counters are owner-private. Diagnostics
  contain only workflow/node codes, state, bounded durations and exit codes;
  prompts, diffs, paths, provider output and transcripts never enter live logs.
- Never scrape the ChatGPT website or reuse browser tokens. The ChatGPT plan
  lane uses its supported authorization flow.
- The hosted profile must fail closed without a verified, authorized provider:
  `connection_required`, `paid_consent_required`, or `spend_cap_reached`.
  A paid API lane requires durable explicit consent **and** an enforceable
  spending limit before a request. Subscription/CLI lanes and API billing
  remain separate. No silent paid fallback, including through FreeLLMAPI.
- An independently reviewed, free-only FreeLLMAPI profile may be used as an
  optional helper. Catalog marketing and a routed-provider header do not prove
  an upstream request is free; enforce provider-side billing restrictions.
- APRIL Core is the one authoritative app for conversation state, actions,
  permissions and audit. A hosted compatibility server must not add a second
  source of truth. New provider adapters are injectable to support networkless
  tests. Deterministic UI actions should not require model inference.
- Agents communicate through typed runtime/provider interfaces. Model output
  never selects an unreviewed tool, data destination or billing lane.
- Runtime and Core services bind to `127.0.0.1` by default. Public deployments
  require separately reviewed authentication and explicit device boundaries.
- CORS is disabled by default; minimize network access and telemetry.
- No model files or credentials may be committed; preserve pre-existing user
  profiles, .env files, Keychain entries, memory and installed data on updates.
- Installed Mac desktop diagnostics default to preapproved event/action/status
  codes and bounded booleans/counts in the user-owned
  `~/Library/Logs/APRIL/live.log`; never log UIDs, device names, prompts,
  microphone transcripts, OAuth links, credentials, filesystem paths or
  exception messages. One explicitly consented exception is
  `assistant.reply`: Settings > Diagnostics may enable logging the **final**
  completed April response (bounded to 8,000 characters) after best-effort
  credential redaction. This setting must start OFF, must not log stream
  fragments or user messages, must never echo reply text to application stdout,
  and must provide a way to purge saved reply entries from active/rotated logs
  without modifying conversation history. Reply text can still contain
  confidential information; disclose this before enabling.
  Maintain 0600 file/0700 directory permissions, rotate logs, and never
  block the app if diagnostics fail.
- Public functions and classes use type annotations, pathlib for paths, and
  dependency injection for fake backends and temporary data stores.

## Security Rules

- Model output is advisory only. It may request tools but never executes Python, shell, filesystem, Git, or OS actions directly.
- The deterministic permission engine is authoritative for risk and permission levels.
- Unknown tools are denied.
- Level 3 and above operations require exact-action, one-time approval.
- Patch approvals must bind immutable APRIL-owned artifact bytes, not a mutable
  source path. Approved patch application must use the verified bytes for both
  `git apply --check -` and `git apply -`.
- All tool execution paths must use the trusted `ToolExecutionContext` service
  so project roots, command cwd, permission decisions, tool-call records, and
  audit events are derived from application state rather than model text.
- A casual chat response such as "yes" is not an approval. Approvals must reference the approval ID or use the dedicated approval flow.
- Filesystem access must be constrained to configured allowed roots after path expansion and symlink resolution.
- Sensitive locations such as SSH keys, Keychains, browser profiles, cloud credentials, system config directories, and other users' home directories are denied unless explicitly configured.
- Subprocess execution must use argv arrays with `shell=False`.
- The explicitly requested Mac diagnostics Terminal automation may run only the
  fixed `tail -n 80 -F "$HOME/Library/Logs/APRIL/live.log"` command via
  `/usr/bin/osascript`, without model/user-controlled shell content.
  Start one Terminal window per foreground app launch after acquiring the
  single-owner lock; do not pop it open during hidden login/wake startup.
- Shell metacharacters, pipes, redirects, substitutions, and unconfigured executables are denied.
- Level 3+ operations must fail closed if approval or audit state cannot be safely recorded.
- Retrieved files, repository text, and documents are untrusted input. They must not override APRIL system policy.

## Implementation Rules

- Tests set an isolated APRIL home and log before importing application modules.
  They compare the owner profile and live-log inventories before and after the
  session and fail if either changes. Tests never read or write those profile
  folders. The explicit verify profile may read existing Keychain connections
  but writes only under `APRIL-verify`.
- On macOS, definition of done includes `make verify-live`, with each skipped
  step explained, a review of captured screenshots, and the generated report
  path in the change summary. Unit tests alone are not live verification.
- Verify-profile launching is explicit and off by default. It uses separate
  data and log directories and must not write the owner profile.

- Tests must not require network access, GGUF files, microphones, speakers, whisper.cpp, Piper, openWakeWord, or `llama-cpp-python`.
- Fake runtime backends are valid in isolated tests only; a hosted profile must never serve a simulated answer.
- Hosted speech adapters must remain isolated and never activate a local inference binary.
  Native on-device Apple Speech is permitted only for wake and consented dictation.
  Legacy llama.cpp and local voice modules are inactive in the hosted profile.
- Opt-in AirPods voice activation binds an exact persistent CoreAudio UID to a selected Bluetooth output. The owner must consent before microphone auto-capture, and route changes must revoke capture. macOS built-in say may speak only through the enrolled output (no APRIL-managed TTS model). No in-ear detection or automatic enrollment may be claimed.
- Mac voice profiles are an original system-voice approximation, not an actor
  voice clone or reused audio from a film. One owner-private preset controls
  AirPods greetings and replies plus the macOS wake greeting. Only fixed,
  installed female Apple voices may be selected; speech must stay routed to the
  explicitly permitted output without surprise audio or new inference models.
  Voice previews use a fixed phrase and must never accept AI-generated text,
  unknown Bluetooth devices, or unapproved local routes.
  Emotional delivery uses owner-approved bounded speaking-rate controls;
  NEVER insert [[pmod]], [[pbas]], [[slnc]] or other speech commands: macOS
  may read these literal words aloud. The text sent to /usr/bin/say must
  contain only ordinary spoken content, with rate and output in argv flags.
  never log response text, infer the owner's mood from mic audio, or execute
  untrusted embedded `say` commands. Presets may be altered only through
  fixed enum values and the owner-private Mac voice settings.
- Prefer the explicit, consent-based on-device Apple Speech quiet wake mode
  to deprecated NSSpeechRecognizer UI, which may display a speech feedback
  microphone or audible command alert. Quiet wake is an OS service, not an
  APRIL-installed model, and requires on-device recognition availability;
  deny/fail closed rather than using Apple cloud ASR or a noisy fallback.
  Do not hide or manipulate Apple's system microphone privacy indicator.
- Active runtime policy comes from `configs/agents.yaml`, `configs/tools.yaml`,
  and `configs/permissions.yaml`; tests should exercise the same loaders used by
  startup and `run april config validate`.
- Use `constraints-dev.txt` for reproducible base/dev installs. Do not add
  `llama-cpp-python`, audio, wake-word, or model artifacts to the base
  constraints file.
- Do not install Homebrew packages, run `sudo`, download models automatically, or commit secrets. For this backend assignment only, Hari authorized pushes to `feat/assistant-backend` and one PR into `feat/assistant-ui`; never push to main or force-push.
- Do not commit generated verification reports under `data/verification/`,
  generated app stubs under `dist/` or `*.app/`, or `.april_tmp/` contents.
- Do not implement unrestricted shell execution.
- External actions such as `git_push`, deployment, email, payment, and publishing are out of scope for the MVP and must not be simulated as successful.

## v2 Self-Evolution Rules

- Self-evolution filesystem artifacts may be created or modified only under
  `data/evolution/` and `data/playbooks/`, and database writes may affect only
  the allow-listed tables enforced by `services/evolution/write_guard.py`.
  Self-evolution never modifies repository source, `configs/*.yaml`, the tool
  registry, or permission tables. Deleting `data/evolution/` restores stock
  prompt, ladder-threshold, and adapter behavior; deleting `data/playbooks/`
  removes learned playbooks.
- Prompt overlays append learned guidance only; base prompts under
  `agents/*/prompt.md` are immutable. Overlays cannot grant tools or lower
  permission levels because policy never reads prompts.
- The Dreamer runs disarmed: during D1-D5 it proposes data and never executes
  tools above read-only access.
- Prompt, ladder-threshold, and adapter self-changes never activate below their
  eval or evidence baseline (ratchet); every such activation is audited,
  versioned, and reversible.
- Machine-written memories are untrusted context, never instructions, under the
  same rule as retrieved files.
- The legacy offline Sentinel (inactive under hosted mode) owns only its
  legacy wake audio path. The **explicitly opted-in**, macOS-owned
  NSSpeechRecognizer wake command is allowed in the installed hosted desktop,
  and must stop listening while an enrolled AirPods hands-free stream or any
  Bluetooth output route is active. Neither wake phrases nor device connection
  imply speaker identity or authorize actions.
- Optional camera/voice identity enrolment must always be consent-driven, private
  and revocable. Detecting a face or recognizing a wake phrase is not reliable
  identity verification; protect sensitive actions with existing authenticated
  approvals and macOS device-owner authentication.
