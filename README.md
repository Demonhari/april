# APRIL

APRIL is a **Mac-only native personal AI assistant**. The installed `APRIL.app`
embeds a Python Core and hosted AI Runtime in one application process, renders
the existing assistant interface using a local WebView, and connects to Claude
and OpenAI only through verified, owner-authorized provider integrations.
Local SQLite keeps conversations, projects, work and memory; macOS Keychain
protects secrets. Permissioned tool/job workers remain sandboxed processes.

There is **no persistent HTTP API listener, phone gateway, mobile app or local
GGUF inference server in the installed desktop's startup path**. The native
bridge does not send bearer tokens to JavaScript. During migration, the Core
route handlers and hosted Runtime still use FastAPI internally through
in-process ASGI compatibility; this is not a Uvicorn server.

## Current desktop architecture

```mermaid
flowchart TD
    UI[APRIL.app WebView] --> JS[Native JS-Python Bridge]
    JS --> CORE[Embedded Core and Permissions]
    CORE --> MEM[(SQLite Memory and Projects)]
    CORE --> KEY[macOS Keychain]
    CORE --> WORKERS[Sandboxed Tool/Job Workers]
    CORE --> RT[Embedded Hosted Runtime]
    CORE --> TRI[TRI-TRIAG Work Orchestration]
    RT --> AI[Authorized Claude/OpenAI Providers]
    TRI --> AI
```

See [single-owner Mac daily-driver acceptance](docs/mac-daily-driver-acceptance.md)
for the exact installation, connection, audio and upgrade release gates.
See [Native Desktop Architecture](docs/native-desktop-architecture.md) for the
actual implementation, compatibility boundaries and verification commands.
The opt-in [AirPods-only automatic voice](docs/airpods-auto-voice.md) feature
recognizes one enrolled Bluetooth audio UID and greets through that headset.
April's **FRIDAY-inspired** voice profile uses an original, measured female
macOS system voice (preferring Irish Moira when installed), shared by AirPods
greetings, replies, and Mac wake greetings. **Settings → Voice** offers a
preview, an installed-voice chooser, speaking-rate control and
**emotional delivery** (automatic, warm, cheerful, reassuring, focused or
neutral, with Off/Subtle/Expressive intensity). The emotional delivery is
local macOS speaking-rate control, not a paid emotion model. It does not
provide neural emotional expression or send audible control codes. Wake mode
defaults to a quiet, on-device macOS Speech listener (no legacy floating
command window or app-generated wake chime). The microphone privacy indicator
remains an operating-system control. See
[Quiet wake and voice delivery](docs/quiet-wake-and-voice-delivery.md) for
macOS Voice Control sound and overlay settings. No actor audio or APRIL AI
speech models are downloaded.
For interactive debugging, see
[April's live desktop diagnostics](docs/live-desktop-diagnostics.md):
every native UI click, device scan, route change, greeting, and wake operation
is recorded using redacted, fixed event codes in `~/Library/Logs/APRIL/live.log`.
**Optionally** enable *Include completed April replies in live logs* under
Settings → Diagnostics to capture the final assistant answer once per turn;
this is off by default because replies may contain personal or confidential
information. The same settings screen can clear saved reply text from current
and rotated logs without erasing conversation history.
For failed native wake, run `./install.sh --voice-doctor` to inspect the
installed Speech/AVFoundation bindings without opening a microphone.
Run `./install.sh --preflight` with Python 3.11–3.13 to check
native imports, WebView assets and embedded Core route registration using
a disposable environment with bundled dependencies; no development packages
are required in your base environment and personal settings are not accessed. Before updating the Mac app, run `make swift-check` to typecheck the native wake helper, then run `./update.sh`.
On non-macOS hosts, `make swift-check` reports that the native check was skipped.
Run `./install.sh` on macOS to build a `.dmg`. The packager builds committed Git HEAD without stashing
or including uncommitted local edits. GitHub Actions is not required for the
personal Mac release. Older sections of this README document retained legacy
CLI/local-model development workflows; they are **not** the active desktop profile.

## Install

APRIL supports Python 3.11 through 3.13 for the Core MVP. Optional local
runtime and voice dependencies remain adapter-isolated.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]' -c constraints-dev.txt
```

`uv.lock` is the authoritative resolved graph. `constraints-dev.txt` is the
checked-in pip compatibility projection for editable installs; CI runs
`scripts/check_dependency_drift.py` so its shared pins cannot diverge from the
lock. `make install-dev` installs the same `.[dev]` graph.

## Configuration

Defaults live in `configs/april.yaml`, `configs/models.yaml`,
`configs/agents.yaml`, `configs/tools.yaml`, and `configs/permissions.yaml`.
These files are active runtime policy, not documentation-only examples.
Environment overrides use the `APRIL_` prefix for local machine settings such
as ports, data paths, model backend, and allowed roots.

Useful local development settings:

```bash
export APRIL_RUNTIME_BACKEND=fake
export APRIL_API_TOKEN=local-dev-token
export APRIL_ALLOWED_FILESYSTEM_ROOTS="$PWD"
```

Both APIs bind to `127.0.0.1` by default. CORS is disabled by default.
The example tokens are development-only. For a non-development local setup,
generate random local tokens without printing them:

```bash
run april setup tokens --output .env
```

Set `APRIL_ENV=production` only after replacing the example tokens. In
production mode APRIL rejects known development tokens at startup.

### First-run bootstrap

`run april setup bootstrap` is a consolidated, **non-destructive, local-only**
first-run helper:

```bash
run april setup bootstrap                 # safe defaults
run april setup bootstrap --apply-profile # also apply the recommended profile
run april setup bootstrap --force         # regenerate tokens even if present
run april setup bootstrap --json          # machine-readable report
run april setup bootstrap --json --show-paths # opt in to absolute local paths
```

It creates APRIL's data/logs/models/vector-index/audit/audio-cache directories
with owner-only permissions; generates API/Runtime tokens into the chosen `.env`
only if absent (never printing full tokens, and refusing to overwrite existing
secrets without `--force`); inspects architecture, CPU count, and memory;
**recommends** a model profile without applying it (apply only with
`--apply-profile`); reports registered models and missing paths, llama-cpp-python
availability, voice dependency/binary/model paths resolved relative to
`APRIL_HOME`, and configured allowed filesystem roots; warns about known
development tokens, `.env.example` placeholders, blank API tokens, and
blank/missing Runtime tokens without printing token values; runs configuration
validation; and prints the exact next commands for fake and real-model
verification. JSON output uses basenames by default to avoid leaking private
local paths; `--show-paths` is the explicit local-operator opt-in for absolute
paths. It never installs Homebrew, Python packages, models, or voice binaries,
and never edits shell startup files.

Development installs can use direct dependency constraints without pulling in
optional runtime or voice wheels:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]' -c constraints-dev.txt
```

`scripts/setup_mac.sh` and `scripts/install_run_april.sh` also use
`constraints-dev.txt` for base/dev editable installs. Optional runtime/voice
extras remain opt-in and are not pinned in the base constraints file.

## Local Models

APRIL never downloads models implicitly. Model files are large local artifacts
and are not committed to Git; tests and CI stay offline and never fetch them.
You can either place existing GGUF files yourself or explicitly run the
manifest-backed downloader on the target Mac.

Register existing local GGUF files with:

```bash
run april model import --role brain --id april-brain --name granite3.3-2b --path /absolute/path/model.gguf --sha256 EXPECTED_SHA256
run april model import --role coding --id april-coding --name qwen3-1.7b --path /absolute/path/model.gguf --sha256 EXPECTED_SHA256
run april model import --role reading --id april-reading --name qwen3-0.6b --path /absolute/path/model.gguf --sha256 EXPECTED_SHA256
```

The first invocation creates an exact one-time approval and prints the command
that accepts the durable `model_import` job. The CLI never copies, hashes,
registers, loads, activates, or selects the model synchronously. The expected
hash must be calculated independently. Imported models remain inactive at
non-selected priority.

CPU-only profiles are local config edits only:

```bash
run april model profile list
run april model profile apply intel_macbook_cpu_low
run april model doctor
run april verify --real-model /absolute/path/model.gguf
run april model benchmark REGISTERED_MODEL_ID --wait
run april model verify REGISTERED_MODEL_ID --wait
```

### Target Mac model install

The default full Mac activation core is `brain`, `coding`, and `reading`;
reasoning remains optional. Obtain the GGUF files manually, calculate each
SHA-256 independently, and submit one durable import per file:

```bash
run april model import --role brain --id april-brain-candidate --name LOCAL_BRAIN \
  --path /absolute/path/brain.gguf --sha256 EXPECTED_SHA256
run april model import --role coding --id april-coding-candidate --name LOCAL_CODING \
  --path /absolute/path/coding.gguf --sha256 EXPECTED_SHA256
run april model import --role reading --id april-reading-candidate --name LOCAL_READING \
  --path /absolute/path/reading.gguf --sha256 EXPECTED_SHA256
run april model doctor
run april verify --all-configured-models \
  --require-real-model \
  --report data/verification/real-model-verification.json
run april acceptance \
  --require-real-models \
  --start-services \
  --report data/verification/mac-readiness.json
```

Voice is opt-in, so model-only Mac activation needs no `--skip-voice`. Supply
voice flags (and `--enable-voice`) only when you actually want to set voice up.

`run april model download` is inspection-only; `--apply` is retired. APRIL does
not download a model automatically. Imports validate and atomically publish
operator-supplied local bytes but remain inactive and non-selected. Importing is
**not** verification: `real_model_ready` and `real_model_verified` remain false
until a real GGUF load/chat/stream/unload verification passes.

Missing files do not crash startup. With the real `llama_cpp` backend, runtime
health reports `degraded` and lists the missing model ids. With the fake backend
(`APRIL_RUNTIME_BACKEND=fake`), health reports `status: ok` with `simulated:
true` — a missing GGUF is informational (still listed under `missing_models`),
because the fake backend never loads model files. Genuine backend/model errors
still report `degraded` in both modes. The `simulated` flag means a fake run can
never be mistaken for real-model readiness; the Desktop Status screen shows a
clear "SIMULATED runtime" badge. Use `APRIL_RUNTIME_BACKEND=fake` for tests and
development without model files.

## What is implemented vs. verified

APRIL separates "implemented and tested against the fake/deterministic backend"
from "exercised against real hardware". The automated suite is large and green,
but a green suite verifies orchestration, permissions, and contracts — **not**
real models, live audio, or native Mac packaging.

| Capability | Status |
|---|---|
| Runtime, Brain routing, agents, permissions, memory, scheduler, documents, desktop SPA | Implemented, fake-backend tested |
| Offline real-readiness report (`run april readiness [--json]`) | Implemented, tested with temp configs |
| Memory vector search (defaults to hashed-token embeddings) | Implemented, fake-backend tested |
| Brain agent-name schema constraint + repair/fallback | Implemented, fake-backend tested |
| Simulated vs. real runtime health (`simulated` flag) | Implemented, fake-backend tested |
| Scoped log/cache cleanup (plan + Level 4 approved apply) | Implemented, security-tested |
| Secure first-run bootstrap (`setup bootstrap`) | Implemented, tested with temp homes |
| Interactive push-to-talk (stop-controlled capture) | Implemented, tested with fake mic + mocked input |
| Real GGUF model load/chat/stream/unload | Implemented; verified only by target-Mac `--require-real-model` reports with local GGUFs |
| Live microphone, whisper.cpp, Piper, wake-word | **Not verified here** — requires your local binaries/models |
| Real-model target-Mac acceptance report | Implemented; runs real checks only when you supply a GGUF |
| Production app packaging/sign/notary/LaunchAgent commands | Implemented; real Apple execution not verified here |

CI and fake verification are not proof of real GGUF readiness. Real-model
readiness is proven only by a target-Mac report that loads, chats, streams, and
unloads the configured local GGUF files:

```bash
run april verify --all-configured-models --require-real-model \
  --report data/verification/mac-readiness.json
```

For routing iteration without specialist switching or tool workflows, use the
isolated diagnostic path. It starts temporary verifier services, never executes
tools, and is not a readiness gate:

```bash
run april verify --routing-only --report data/verification/routing-only.json
```

Live microphone/wake-word and Apple signing/notarization remain separate
target-Mac checks.

### Offline readiness check

Before starting anything, ask APRIL what is still missing for real local-model
readiness. This is offline and inert: it reads only configs/env, starts no
service, loads no model, opens no microphone, downloads nothing, and installs
nothing. It prints actionable commands only; paths and tokens are redacted.

```bash
run april readiness          # human-readable table; exit 1 on blockers
run april readiness --json   # machine-readable report; exit 1 on blockers
```

It reports, with a blocker/warning/skipped verdict each: the runtime backend
(fake vs `llama_cpp`), whether the `llama-cpp-python` extra is installed, which
configured GGUF model files are missing, the whisper.cpp / Piper / wake-word
artifacts (only blocking when voice is enabled), whether default development
tokens are still active, audit-chain integrity, and the exact next command for
each gap. A corrupt, unavailable, or size-limited audit is a blocker; a
genuinely empty new audit is valid. The JSON `*_preflight_ready` fields mean
prerequisites appear present; `real_model_ready` and `voice_ready` remain false
because offline readiness does not load a GGUF or run live voice verification.
Readiness never repairs anything, but exits nonzero when a safety blocker is
present. A large audit is reported as unverified and can be checked fully with
`run april audit verify --json`.

If recovery is appropriate, keep the owner-reviewed steps separate: verify the
active chain, run `run april audit recover --reason "owner-reviewed repair"`
and inspect the returned plan, then run the exact returned `--approve` command
with its plan ID/digest and the exact returned `--apply` command with its
approval ID. Planning creates a quarantine backup, manifest, and recovery
journal entry without replacing the active log or anchor. Applying creates a
new verifiable chain; the old bytes remain unverified historical evidence.
Afterward rerun `run april audit verify --json`, `run april readiness`, real
model verification, and `run april start --preflight`.

`run april verify --fake` uses an isolated temporary application and audit home;
its passing audit check does not validate or repair the audit chain in the normal
APRIL home. Synthetic recovery tests likewise never recover a real installation.
An unavailable anchor or log is an access/verification failure, not evidence of
corrupt history; a corrupt chain requires the separate reviewed recovery flow.
Recovered historical bytes remain unverified evidence and are never advertised
as newly authenticated.

### Memory embeddings (honest default)

Local memory and repo/document vector search default to **deterministic
hashed-token embeddings**. Hashed-token is **safe and fully offline, but it is
not strong semantic memory** — it matches on token overlap, not meaning.
**Runtime-local embeddings are the recommended hardened memory path**: semantic
vectors served by a local embedding-role GGUF through April Runtime. They are
used only when you both register a local embedding-role GGUF and set
`memory.embedding_provider=runtime-local` (`APRIL_MEMORY_EMBEDDING_PROVIDER`).

APRIL never chooses or downloads an embedding model for you. Diagnose and set one
up with explicit, dry-run-by-default commands:

```bash
# Diagnose the active provider, configured model, file existence, index match,
# whether a reindex is required, and the exact next command — read-only:
run april memory doctor
# Optionally prove the local embedding actually serves vectors via /runtime/embed:
run april memory doctor --verify-runtime-embedding
# Register a local embedding GGUF and switch to runtime-local (dry-run unless --apply):
run april model import --role embedding --id april-embedding --name LOCAL_EMBEDDING --path /absolute/path/to/embedding.gguf --sha256 EXPECTED_SHA256
```

Every reader and writer of the local vector index — the API container and the
`repo_indexer`, `document_indexer`, and `document_search` tools — resolves the
same configured provider, so **hashed-token and runtime-local vectors are never
silently mixed**. If `runtime-local` is requested but the local embedding model
is unavailable, the system keeps the existing **audited fallback** to hashed-token
(rather than switching spaces mid-flight) and makes that fallback highly visible
in `run april memory doctor`, the Core API `/readiness` `embeddings` block, the
go-live hardening warnings, and the Desktop Readiness screen. **Switching
embedding providers changes the vector space and requires a
`run april memory reindex`** — `memory doctor` and `/readiness` always print the
exact reindex command.

## Backends, Verification, and Honest Status

APRIL has three clearly separated execution paths. Do not assume one is verified
because another is.

- **Fake-backend development (`APRIL_RUNTIME_BACKEND=fake`).** Deterministic,
  needs no model files **and no voice artifacts**, and is what the automated
  suite and `run april verify --fake` exercise. A green test suite verifies the
  orchestration, permissions, memory, indexing, and API contracts — it does
  **not** verify any real model, audio device, or native window. Passing
  fake/mocked tests does not make a component production-ready.
- **Real llama.cpp runtime (`APRIL_RUNTIME_BACKEND=llama_cpp`, the default).**
  Requires the optional `.[runtime]` extra (`llama-cpp-python`) and local GGUF
  files that **you** provide. APRIL never downloads or commits models; the
  `models/` directory ships empty.
- **Optional voice dependencies.** Voice is **off by default** and entirely
  local; core/fake verification never needs it. Enabling it is a deliberate,
  two-part step: keep the portable `configs/april.yaml` defaults and use
  `run april setup voice --apply` to store machine-local paths and enable state
  in the ignored `${APRIL_HOME}/.env` (add `--enable` only when desired).
  Install the `.[voice]` extra (`sounddevice`, `openwakeword`) plus the
  whisper.cpp and Piper binaries/models you provide. While voice is disabled,
  missing voice artifacts are *skipped* by
  readiness and target-Mac verification — never treated as blockers. Once a
  microphone, whisper.cpp (STT), and Piper (TTS) are configured, **push-to-talk
  (`run april voice ptt`) works without any wake-word model**. Hands-free
  wake-word listening for "April" additionally requires a configured local
  openWakeWord model at `voice.wake_word_model_path`; APRIL never downloads or
  trains one. The voice pipeline has unit tests against synthetic PCM only; live
  microphone, openWakeWord, whisper.cpp, and Piper have not been verified in this
  environment.

`.env.example` documents `APRIL_RUNTIME_BACKEND` as commented-out: the effective
default is `llama_cpp` to match `configs/models.yaml`. Uncomment `=fake` only for
development and the deterministic verification flows.

### Verification ladder

APRIL has one clearly-runged verification ladder. Each rung has an exact command,
and a higher rung never silently inherits a lower rung's pass. **Fake/offline
verification is not real-MacBook readiness.**

The intended order from a fresh checkout to a hardened daily local assistant is:

- **A. Fake developer verification** — on macOS,
  `APRIL_RUNTIME_BACKEND=fake run april verify --fake`; on Linux/CI,
  `APRIL_RUNTIME_BACKEND=fake run april verify --fake --development-unsandboxed-override`.
  The explicit Linux flag is development-only and reports that OS-enforced
  network/filesystem isolation was unavailable. Both commands prove
  orchestration/permissions/contracts only.
- **B. Real model core verification** — `run april verify --all-configured-models --require-real-model`. Real GGUF load/chat/stream/unload, strict-JSON brain routing with no fallback, specialist switching.
- **C. Go-live core proof** — `run april go-live --write-report --start-services`. Reports **`real_model_core_status`** separately from the hardened rung.
- **D. Full real workflow/security verification** — `run april verify --workflow --real-model`. Real routing smoke **plus** the full deterministic security checklist (patch approve/apply/replay/tamper/path-escape/repo-override/cwd-forcing/allowlist + audit/tool_call/agent_run records).
- **E. Runtime-local embeddings + memory reindex** — durable local embedding import, explicit provider selection, then `run april memory reindex --wait`.
- **F. Voice push-to-talk live verification** — `run april voice doctor` then `run april voice verify-live`.
- **G. Wake-word live verification** — `run april voice verify-wake-live` (requires a configured wake-word ONNX model).
- **H. Desktop / native app** — comes later; the Desktop Readiness screen only reads sanitized `/readiness` and redacted reports.

**Real model core ready is not the same as fully hardened go-live ready.** The
go-live report and the Desktop Readiness screen state both explicitly:

- **`core_real_model_ready` / `real_model_core_status`** — the honest "does the real
  GGUF path work end to end?" rung: backend is `llama_cpp`, llama-cpp-python is
  present, all configured core chat GGUFs are present, real load/chat/stream/unload
  passes, strict brain routing passes without fallback, and specialist switching
  passes where applicable. It is **independent of hardening**.
- **`hardened_go_live_ready` / `hardening_warnings`** — additionally requires no
  default/placeholder/blank tokens and runtime-local embeddings (plus any other
  hardening blocker cleared). A hardening advisory holds `final_status` at
  `warning` and is surfaced as "Hardened go-live: warning because …", but it
  **never hides a ready real-model core** and a fake/partial run is never labelled
  real-ready.

| # | Rung | Exact command |
|---|------|---------------|
| 1 | Fake-backend developer verification | macOS: `APRIL_RUNTIME_BACKEND=fake run april verify --fake`; Linux/CI: `APRIL_RUNTIME_BACKEND=fake run april verify --fake --development-unsandboxed-override` |
| 2 | Offline config validation | `run april config validate` · `run april readiness` |
| 3 | Real runtime preflight | `pip install -e '.[runtime]'` then `run april readiness` (backend `llama_cpp`, GGUFs present) |
| 4 | Real model chat/stream verification | `run april verify --all-configured-models --require-real-model --report data/verification/mac-readiness.json` |
| 5 | Real specialist switching verification | same `--all-configured-models` run (verifies brain-resident specialist switching) |
| 6 | Real workflow + full security checklist | `run april verify --workflow --real-model /absolute/path/to/model.gguf --report data/verification/workflow-real.json` (real routing smoke **plus** the deterministic patch/security checklist) |
| 6b | Runtime-local embeddings + reindex | `run april memory doctor` · `run april model import --role embedding … --sha256 …` · explicit provider selection · `run april memory reindex --wait` |
| 7 | Voice push-to-talk verification | `run april voice doctor` then `run april voice verify-live --report data/verification/voice-live.json` |
| 8 | Wake-word verification | `run april voice verify-wake-live --report data/verification/wake-live.json` (requires a configured wake-word ONNX model) |
| 9 | Desktop verification | `run april desktop` → Readiness screen (reads only sanitized `/readiness` + redacted report endpoints) |
| ★ | Real-Mac go-live proof (folds 1–5) | `run april go-live --write-report --start-services` (reports core vs hardened separately) |

Ground rules that hold at every rung:

- **GGUF model files are intentionally not committed** and never downloaded
  automatically — you place them locally (`models/` ships empty).
- **APRIL does not use Ollama.** April Runtime is the only local model server.
- **llama.cpp is hidden behind April Runtime.** Only
  `services/april_runtime/llama_cpp_backend.py` may import `llama_cpp`; agents and
  the Core API reach models over loopback HTTP.
- **Fake verification is not real-MacBook readiness.** A green `--fake` run proves
  orchestration, permissions, and contracts, not real models, audio, or packaging.
  Its application and audit checks use an isolated temporary APRIL home, so a
  passing temporary audit check does not verify or repair the normal APRIL home.
  Fake-model results are not model quality/performance evidence, and sandbox
  checks describe the current host's capability.
- **External actions stay disabled** unless explicitly enabled in config
  (`permissions.external_actions_enabled`).

Rungs 4–6 and ★ write redacted JSON under `data/verification/` (Git-ignored). The
routing section of the real-model report records `total`, `passed`,
`schema_valid_count` (valid structured decisions), `failures`, `fallback_count`,
`model_repair_count`, and a redacted per-case `cases[]` list (fixture id +
structural verdicts + routing method only — never prompts or generated text). In
real-model-required mode a schema-valid *fallback* decision counts as a failure,
so deterministic fallback can never be silently accepted as a pass.

### Daily-driver operation

Once APRIL is set up, the **normal command to run before relying on it** is the
daily-driver doctor — one read-only summary that folds config validation, offline
readiness, report freshness, the config fingerprint, the embedding/memory doctor
signals, and the voice milestone into three headline rollups plus exact next
commands:

```bash
run april doctor --daily-driver          # human table
run april doctor --daily-driver --json   # machine-readable, redacted
```

It never opens the microphone, never mutates config, and never loads a model
(real verification stays opt-in via `--run-real-checks`, which runs the existing
verifiers *first* and then summarizes). Example:

```
APRIL daily-driver doctor — warning

Core real model: ready
Workflow security: not_run
Hardened go-live: warning
Reason: development tokens, hashed-token embeddings

Next commands:
  run april setup tokens
  run april model import --role embedding --id april-embedding --name LOCAL_EMBEDDING --path /absolute/path/to/embedding.gguf --sha256 EXPECTED_SHA256
  run april memory reindex
  run april verify --workflow --real-model /absolute/path/to/model.gguf --report data/verification/workflow-real.json
```

Supporting commands:

- **`run april setup checklist`** — read-only first-run onboarding checklist that
  prints the recommended order (install → tokens → models → validate → verify →
  go-live → embeddings → reindex → optional voice → optional desktop) and marks
  each step `done` / `warning` / `blocker` / `next`. It detects state only; it
  never installs, downloads, or mutates anything.
- **`run april start --preflight`** (add `--fake` for development) — runs a safe
  startup preflight (config valid, tokens hardened in production, audit-chain
  integrity, backend not fake unless `--fake`, model files present, writable
  db/index/log/report paths, ports available, no stale locks) and **refuses to
  start services unless preflight passes**. Preflight itself starts nothing and
  loads no model; fake mode does not waive audit integrity.

Audit integrity is also a mandatory gate for normal `run april`, `chat`, `ask`,
desktop, voice, daemon, and bare `april` startup paths. `--fake` changes only
the runtime backend; it cannot bypass the selected home's audit gate. A blocked
daemon remains in a bounded diagnostic state until the owner explicitly
restarts it after recovery, so LaunchAgent `KeepAlive` cannot create a crash
loop. Use this sequence after the audit is valid:

```bash
run april audit verify --json
run april readiness
run april start --preflight
april
```

**Reports can become stale.** Each newly generated real-model / workflow /
go-live report embeds a *redacted, local* config fingerprint (Item below). A
report is stale when it is older than its per-type TTL (real-model / workflow /
go-live: 7 days; voice-live / wake-live: 30 days) **or** when its embedded
fingerprint no longer matches the current configuration — so APRIL can say
"latest real-model report is stale because config changed after it was
generated." No Git is required; if no fingerprint is available, freshness falls
back to timestamps only. Freshness is surfaced in the daily-driver doctor, the
Core API `/readiness` `reports` block, and the Desktop operator console.

**Config fingerprinting is redacted and local.** The fingerprint
(`april_common/config_fingerprint.py`) is a short digest over *structural*
config only — model ids/roles/backends/basenames/chat-format presence, the
runtime backend, the embedding provider/model id, whether voice is enabled and
which voice artifact slots are configured, and the structural permission policy.
It never contains tokens, absolute paths, the local username, environment
variables, raw GGUF metadata, prompts, transcripts, or patch contents. Rotating a
secret token does not change it; changing a model or provider does.

**Desktop stays read-only.** The Desktop Readiness screen opens with a compact
*operator console* (core real model, hardened go-live, workflow security, memory
embeddings, voice milestone, tokens, runtime, last report age, and the next
command). It reads only the sanitized `/readiness` and redacted report endpoints —
it never starts a model, opens the microphone, or shows a secret or absolute
path. Mutations still require the explicit approval flows.

**Voice is optional and should be verified after the core is stable.** It is not
part of the first real-model go-live milestone; configure and live-verify it
(`run april voice doctor`, `run april voice verify-live`) once the real-model core
and hardened go-live are green.

### Exact Mac verification order

On a target Mac, run setup and verification in this order (or run
`run april setup checklist` at any time to see which of these are already done):

1. `run april readiness`
2. `run april setup bootstrap`
3. `run april setup tokens` if bootstrap reports token warnings
4. `run april model profile apply intel_macbook_cpu_low`
5. Validate local GGUFs with `run april setup models ... --dry-run`, then import each model through exact-approved `run april model import ... --sha256 EXPECTED_SHA256`.
6. `pip install -e '.[runtime]'`
7. `run april verify --all-configured-models --require-real-model --report data/verification/mac-readiness.json` — real model **core** verification.
8. `run april verify --workflow --real-model /absolute/path/to/model.gguf --report data/verification/workflow-real.json` — real routing smoke **plus** the full deterministic security checklist.
9. `run april go-live --write-report --start-services` — the real-model-only go-live proof (real models + strict-JSON routing without fallback + specialist switching + clean service lifecycle). It reports **`real_model_core_status`** separately from **`hardened_go_live_ready`**, so a working real-model core is never hidden behind a hardening warning (dev tokens, non-runtime-local embeddings).
10. Hardened memory (recommended): import Nomic manually with `run april model import --role embedding ... --sha256 EXPECTED_SHA256`, select `runtime-local` explicitly, then run `run april memory reindex --wait`. Switching providers changes the vector space, so the reindex is required.
11. Optional voice (not part of the first real-model go-live milestone) setup/doctor/live verification: `run april setup voice --whisper-binary /path/to/whisper.cpp/main --whisper-model /path/to/ggml-base.en.bin --piper-binary /path/to/piper --piper-model /path/to/voice.onnx --dry-run`, `run april voice doctor`, then `run april voice verify-live --report data/verification/voice-live.json`. The Core API `/readiness` reports a single redacted `voice_milestone` (`disabled` → `not_configured` → `push_to_talk_ready` → `wake_word_ready` → `full_voice_loop_ready` → `live_verified` → `wake_live_verified`).

Thereafter, `run april doctor --daily-driver` is the one command to run before
relying on APRIL each day, and `run april start --preflight` is the safe way to
bring services up.

Blank API tokens never authenticate, even in development/test. If
`APRIL_API_TOKEN` is empty, protected endpoints fail closed with an auth/config
error; the default `local-dev-token` still works for local development.

### Real-model verification

The optional GGUF test and the real-model verification flow read
`APRIL_TEST_GGUF_PATH`. They skip clearly when it is unset and never download a
model:

```bash
# Run only the optional real-GGUF pytest (skips cleanly when the var is unset):
APRIL_TEST_GGUF_PATH=/absolute/path/to/model.gguf .venv/bin/python -m pytest tests/test_real_model_optional.py

# End-to-end real-model verification (load / chat / stream / unload):
run april setup models \
  --brain /absolute/path/granite.gguf \
  --coding /absolute/path/qwen-coding.gguf \
  --reading /absolute/path/qwen-reading.gguf \
  --dry-run
run april verify --real-model /absolute/path/to/model.gguf
run april model benchmark REGISTERED_MODEL_ID --wait
run april verify --target-mac --require-real-model /absolute/path/to/model.gguf
run april verify --all-configured-models --require-real-model --report data/verification/mac-readiness.json
run april verify --workflow --real-model /absolute/path/to/model.gguf --report data/verification/workflow-real.json
```

`run april setup models` is validation-only. Synchronous `--apply` is retired;
each model is accepted through the persistent import job with exact approval,
staging, atomic publication, and rollback. It never downloads or installs
anything.

#### Machine-readable acceptance report

`run april verify --target-mac` accepts `--report PATH` to write a redacted JSON
acceptance report:

```bash
run april verify --target-mac \
  --require-real-model /absolute/path/to/model.gguf \
  --report data/verification/mac-report.json
```

The report contains **no** prompt content, generated text, tokens, secrets, or
absolute paths (only a model path *basename*). It records timestamp, OS/CPU
architecture, Python version, selected backend, model id/role/basename/
quantization, load success and duration, chat/structured-JSON/streaming/unload
success, first-token latency, output token count and tokens-per-second, context
size, process RSS, routing-eval totals and accuracy, explicitly skipped checks
with reasons, and a final `pass` / `degraded` / `fail` summary.

Structural correctness is the default acceptance criterion (Macs vary widely in
speed). Optional `--min-tokens-per-second`, `--max-load-seconds`, and
`--max-first-token-latency-seconds` thresholds only **downgrade** an otherwise
structurally-passing run to `degraded`; they never hard-fail on speed alone. When
no real model is supplied the real-model section is marked `attempted: false`, the
checks are listed as skipped with reasons, and the summary can never be `pass` —
the run is never silently relabeled as real-model verified.

For full Mac readiness, use the multi-model verifier:

```bash
run april verify --all-configured-models \
  --require-real-model \
  --report data/verification/mac-readiness.json
```

`--mac-readiness` is the same command. The Brain must load/chat/stream/unload,
produce structured Brain JSON, and remain usable through specialist switching.
Specialists must load/chat/stream/unload and pass a role smoke check. Coding and
system-action smokes validate tiny JSON schemas; prompts and outputs are not
stored in reports. Optional routing evals can be enabled with
`APRIL_VERIFY_ROUTING_EVALS=1`; they are diagnostics, not part of the default
core load/chat/stream/unload readiness proof. Missing optional specialists are
skipped/degraded, not passed. Useful gates include `--max-rss-mb`,
`--min-tokens-per-second`, `--max-load-seconds`, and
`--max-first-token-latency-seconds`. Fake or simulated runs can never set
`real_model_verified: true`.

The multi-model report sets `real_model_verified` only when the required core
model set is verified. Partial success is reported separately through
`any_real_model_passed` and `verification_level`:

- `none`: no real model was exercised and passed, or the backend is fake.
- `partial`: at least one real model passed, but the core model set is not
  verified.
- `core`: brain passed, coding passed if configured, reading passed if
  configured, the backend is real, and no required core role failed.
- `all`: every configured model exists, was exercised, passed acceptance gates,
  and specialist switching passed when applicable.

#### One-command MacBook Pro acceptance gate

`run april acceptance` composes config validation, offline readiness,
deterministic fake verification, and (on request) real-model and live-voice
checks into a single `pass` / `warning` / `fail` status with an honest
`acceptance_level` (`fake_sanity` → `real_models` → `real_models_plus_voice` →
`full_wake_voice`). It is **fake/local sanity only** by default and reports a
**warning** (exit 0), never a silent pass, unless real models are required (or you
pass `--allow-sanity-pass` for a clean fake-only run).

```bash
# Fake/local sanity (warning unless --allow-sanity-pass):
run april acceptance --write-report

# Real-model acceptance:
run april acceptance --require-real-models --write-report

# Wake-word plumbing with fake services:
run april acceptance --wake-word-live --start-services --fake-services --write-report

# Full target-Mac acceptance (real models + both live-voice paths):
run april acceptance \
  --require-real-models \
  --voice-live \
  --wake-word-live \
  --start-services \
  --write-report
```

`--require-real-models` fails if the runtime backend is fake or any configured
chat model is missing/unavailable. `--start-services` starts missing services for
the live checks and always stops the ones it started (even on failure, timeout, or
Ctrl-C) unless `--keep-services-running`; `--fake-services` uses the fake runtime
for plumbing only and cannot be combined with `--require-real-models`.

#### Real-Mac go-live proof

`run april go-live` is the **real-model-only** sibling of `run april acceptance`.
Where acceptance can report a fake/local sanity pass, go-live exists to prove the
real thing and make the readiness ladder explicit on this Mac:

1. fake/local plumbing works,
2. real GGUF models are installed,
3. real models load / chat / stream / unload,
4. the Brain produces strict-JSON routing with the **real** brain model (no
   fallback),
5. specialist model switching keeps the brain resident, and
6. APRIL is actually ready on this Mac.

It reuses the existing verification primitives (offline readiness, the
all-configured real-model verifier with `require_real_model=True`, the strict-JSON
routing eval, and specialist switching) and folds them into a single redacted
`pass` / `warning` / `fail` report under `data/verification/go-live-<timestamp>.json`.

The report separates the **real-model core** from the **hardened go-live** rung so
a working model path is never hidden behind a hardening advisory:

- `core_real_model_ready` (bool) and `real_model_core_status` (`ready` / `fail` /
  `not_run`) — true only when the backend is `llama_cpp`, llama-cpp-python is
  present, all configured core chat GGUFs exist, real load/chat/stream/unload
  passes, strict brain routing passes **without fallback**, and specialist
  switching passes where applicable.
- `hardened_go_live_ready` (bool), `hardening_warnings`, and `hardening_blockers`
  — the additional hardening rung (no default/placeholder/blank tokens,
  runtime-local embeddings configured and available). A hardening advisory keeps
  `final_status` at `warning` and is printed as "Real model core: ready" /
  "Hardened go-live: warning because runtime-local embeddings are not configured".

The same distinction is surfaced by the CLI output, the JSON report, the Core API
`/reports` sanitizer (`go_live` summaries), and the Desktop Readiness screen.

```bash
# Real-Mac go-live proof (also prove a clean main-service start/stop):
run april go-live --write-report --start-services

# Read-only proof, JSON to stdout:
run april go-live --json
```

Go-live is **read-only by construction**: no config mutation, no model download,
no package install, no microphone, no wake-word listening, no TTS, and no external
network. It never records audio.

Status rules:

- **PASS** only when config validates, the backend is `llama_cpp`,
  `llama-cpp-python` is installed, every configured chat GGUF is present, real-model
  acceptance passes with `real_model_verified`, the brain routing report exists and
  passes **without fallback**, specialist switching is verified when more than one
  chat model is configured, and no hardening advisories remain (development tokens,
  non-runtime-local embeddings).
- **WARNING** when fake/local plumbing is fine but real acceptance was not
  requested or could not run, voice is disabled, tokens are still development
  defaults, runtime-local embeddings are not configured, or the desktop is still
  unsigned/dev-only.
- **FAIL** when config is invalid, the backend is fake, `llama-cpp-python` is
  missing, a required GGUF is missing, real load/chat/stream/unload fails, brain
  routing falls back during the real routing eval, specialist switching fails, or
  requested services fail to start/stop cleanly.

**Voice is not required for the first real-model go-live milestone.** A disabled
voice stack is a skipped/warning note, never a failure — live voice belongs to a
later `full_wake_voice` milestone (`run april setup voice`, then
`run april voice verify-live` / `verify-wake-live`).

#### Go-live sequence (fake → real → proof → voice)

Fake verification is **not** Mac readiness; the go-live proof is real-model-only.

```bash
# A. Development sanity (fake plumbing only — not Mac readiness):
.venv/bin/python -m pytest -q -x
APRIL_RUNTIME_BACKEND=fake .venv/bin/python -m apps.runner.main april verify --fake

# B. Real model evidence (after manual local import and manual selection):
pip install -e '.[runtime]'
run april model doctor

# C. Go-live proof (real-model-only):
run april go-live --write-report --start-services

# D. Optional later voice milestone (full_wake_voice):
run april setup voice ...
run april voice verify-live ...
run april voice verify-wake-live ...
```

`run april setup mac-activation` remains useful as a dry-run validator and for
voice-only setup. Its synchronous model-registration path is retired: supplying
model paths together with `--apply` fails closed and points to `run april model
import`. Import all GGUFs through durable exact-approved jobs first. Imports
never activate or select a model; selection is a separate manual follow-up.

Voice remains opt-in. Configure and verify it through `run april setup voice`,
`run april voice verify-live`, and `run april voice verify-wake-live`.

`run april reports` browses the redacted reports under `data/verification`
read-only (`list`, `latest`, `show PATH`, `show-latest --type <type>`, and a
dry-run-by-default `clean --older-than-days N`):

```bash
run april reports list
run april reports latest
run april reports show-latest --type acceptance
run april reports show-latest --type go_live
run april reports clean --older-than-days 14 --dry-run
```

The Core API mirrors this read-only at `GET /reports`, `GET /reports/latest`, and
`GET /reports/latest/{report_type}` (now including `go_live`), and the Desktop
dashboard surfaces the latest acceptance/activation/go-live status.

See [docs/macbookpro-acceptance.md](docs/macbookpro-acceptance.md) for the full
target-Mac acceptance walkthrough.

Reports under `data/verification/` are generated local artifacts and ignored by
Git. The Desktop Readiness screen reads sanitized summaries from
`GET /verification/report/latest` and `GET /verification/reports`; it never
shows raw report JSON, prompt text, generated text, tokens, raw tool arguments,
transcripts, audio paths, or full paths. Latest reports can be filtered with
`type=any`, `type=real_model`, `type=voice_live`, or `type=workflow`. Report
history is sorted by safe report time (`generated_at`, then `timestamp`, then
filesystem mtime fallback).

`real_model`, `voice_live`, and `workflow` reports are separate verification
axes. Real-model verified level is based only on `multi_model`/`target_mac`
reports. Voice live verified is based only on `voice_live` reports. Workflow
reports show daily-use workflow coverage and do not imply real-model
verification unless their sanitized payload explicitly says so.

Fake soak is local and non-destructive:

```bash
run april verify --soak --fake --minutes 10 --report data/verification/soak.json
```

### Reproducible development environment

`uv.lock` is the dependency source of truth. The pip compatibility projection
is checked mechanically against it:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]' -c constraints-dev.txt
python scripts/check_dependency_drift.py
```

`constraints-dev.txt` intentionally excludes `llama-cpp-python`, voice wheels, and
GGUF files; install those separately when you opt into the real runtime or voice.

The setup scripts accept Python 3.11, 3.12, or 3.13, honor `PYTHON_BIN` (and
`PYTHON` for the wrapper installer), choose a deterministic fallback, and print
the selected executable/version. They never install Homebrew, use `sudo`,
download models, or edit shell startup files unless `--add-to-path` is supplied.

### Intel vs Apple Silicon setup

`run april model recommend` inspects this machine (architecture, CPU count,
memory) and prints a profile recommendation, the expected backend, and the exact
commands you may run. It never installs, downloads, switches configuration, edits
shell files, or sends data.

- **Intel MacBook Pro (CPU-only).** No Metal. Keep contexts/batches conservative,
  one small brain model resident, specialists loaded on demand:

  ```bash
  run april model profile apply intel_macbook_cpu_low
  ```

- **Apple Silicon MacBook Pro.** Use an **arm64** Python and a Metal-enabled
  `llama-cpp-python` build (`n_gpu_layers: -1` offloads all layers). Unified
  memory is shared with the GPU; specialists are evicted on idle:

  ```bash
  python3 -c "import platform; print(platform.machine())"  # expect: arm64
  run april model profile apply apple_silicon_macbook
  ```

### Native desktop limitations

`run april desktop` serves a local SPA over authenticated loopback HTTP. The
optional `--native` window uses `pywebview` (`.[desktop]` extra) and fetches the
token through a minimal JS bridge. The app is **not** a signed/notarized macOS
application and does not launch at login. Those, like git push, email, payments,
deployment, cloud sync, telemetry, and model downloading, are explicitly out of
scope (see "Out of scope / later milestones").

## Hari's Local Setup Path

1. Install APRIL:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
make install-global-force
export PATH="$HOME/.local/bin:$PATH"
```

2. Import local GGUF models with `run april model import`.
3. Apply the Intel MacBook CPU profile:

```bash
run april model profile apply intel_macbook_cpu_low
```

4. Run model and fake verification:

```bash
run april model doctor
run april verify --fake
run april verify --real-model /absolute/path/model.gguf
run april eval brain --real-model /absolute/path/model.gguf
```

5. Configure machine-local voice overrides with `run april setup voice --dry-run`,
   then `--apply` (and optionally `--enable`), and run:

```bash
run april voice doctor
run april voice test-record --seconds 3
run april voice test-stt /path/to/audio.wav
run april voice test-tts "Hello Hari"
```

6. Start daily CLI usage:

```bash
run april --fake --oneshot ask "April, plan my work today."
run april ask "April, plan my work today."
```

## Start Services

The controlled operational startup path is `run april start --preflight` after
the audit verification and readiness commands above. The following direct
commands are retained for development diagnostics only; they are not a way to
bypass the audit gate:

Terminal 1:

```bash
make run-runtime
```

Terminal 2:

```bash
make run-api
```

CLI:

```bash
make cli
april health
april ask "April, plan my work today."
april models
```

## Run APRIL From Any Folder

Recommended zsh setup:

```bash
cd april
scripts/setup_mac.sh --base --global --add-to-path
source ~/.zshrc
run april --fake
```

Alternative without modifying shell config:

```bash
cd april
scripts/setup_mac.sh --base
make install-global
export PATH="$HOME/.local/bin:$PATH"
run april --fake
```

Fallback that always works after install, even before PATH reload:

```bash
"$HOME/.local/bin/run" april --fake
```

`run april` locates `APRIL_HOME`, starts April Runtime and the Core API when
they are missing, waits for both localhost health checks, then opens interactive
CLI chat. It does not start voice, wake-word, or microphone services. Services
still bind to `127.0.0.1`. Real GGUF models are optional for MVP testing; use
`--fake` to run with the fake backend.

Useful launcher commands:

```bash
run april --fake
april-run doctor
run april doctor
run april config validate
run april verify --fake
run april verify --workflow
run april verify --target-mac
run april model doctor
run april model profile list
run april status --json
run april status
run april stop
run april restart
run april logs --tail 100
run april ask "April, plan my work today."
run april health
run april models
run april approvals
run april approve APPROVAL_ID
run april deny APPROVAL_ID
run april agent run coding_agent "Inspect this repository" --project-id PROJECT_ID
run april config inspect
run april setup tokens --output .env
run april setup bootstrap
run april verify --target-mac --report data/verification/mac-report.json
run april reminder list
run april reminder create "stand up" --due-at 2026-06-21T09:00:00Z
run april reminder delete REMINDER_ID
run april task list
run april briefing
run april voice health
run april voice doctor
run april voice devices
run april voice test-record --seconds 3
run april voice test-stt /path/to/audio.wav
run april voice test-tts "Hello Hari"
run april voice ptt
run april voice listen
run april memory doctor
run april eval brain --fake
```

The global installer also installs an APRIL-owned `april` wrapper for bare
session attachment and one-shot CLI use from any directory:

```bash
april
april "plan my work today"
april chat
```

`run` and `april-run` remain the runner/diagnostics entry points. All three
wrappers use the repository `.venv` when present and otherwise a provisioned
`python3.11`; shell activation is not required. `april --help` and offline
diagnostics inspect local state only and do not start services or the
microphone.

`run april --fake` starts missing services with `APRIL_RUNTIME_BACKEND=fake`
without editing `.env`. Services still bind to `127.0.0.1`; PID files are under
`data/run/`, and logs are written to `logs/runtime.log` and `logs/api.log`.

Uninstall only APRIL-owned wrappers:

```bash
make uninstall-global
```

Troubleshooting `zsh: command not found: run`:

Cause: the APRIL wrapper is not installed or `~/.local/bin` is not in PATH.

Temporary fix for the current shell:

```bash
cd april
make install-global
export PATH="$HOME/.local/bin:$PATH"
run april --fake
```

Permanent zsh fix:

```bash
cd april
make install-global-path
source ~/.zshrc
run april --fake
```

If `run` resolves to a different command, inspect with:

```bash
april-run doctor
```

Then force-replace only when you intend to replace the existing `run` command:

```bash
make install-global-force
```

## Approval Example

```bash
april ask "Apply the fix." --project-id PROJECT_ID
april approvals
april approve APPROVAL_ID
```

APRIL never treats a casual "yes" inside chat as approval. Approval must reference the exact approval ID or use the dedicated CLI/API approval flow. Before an approved tool runs, APRIL reloads the approval, revalidates current tool policy for the scoped agent, verifies the exact argument hash, records the tool call, consumes the approval once, and audits the outcome.

For natural chat code changes such as `april ask "Apply the fix." --project-id
PROJECT_ID`, the Coding Agent now runs through the structured specialist loop:
it can inspect project files, ask `patch_generator` to create an immutable patch
artifact, ask `patch_applier` to apply it, suspend for approval, and resume the
same agent run after approval returns the exact tool result.

Patch proposals are stored in APRIL's content-addressed artifact store under
`data/artifacts/patches/`. The artifact may live outside the selected
repository, but every patch target must still resolve inside the selected
project. Patch approvals bind the artifact ID, patch SHA-256, exact byte length,
affected paths, selected project ID, repository root, available Git state,
expected side effects, expiry, and approval ID. Before applying, APRIL loads the
approved immutable bytes, recalculates the digest, validates target paths again,
then runs `git -C REPO apply --check -` and `git -C REPO apply -` against those
same in-memory bytes. Git commit approvals bind the exact staged diff digest,
staged tree ID, commit message, and repository identity.

## Repository Analysis Example

```bash
export APRIL_ALLOWED_FILESYSTEM_ROOTS="$PWD"
april project add "$PWD"
april ask "April, check why the animation in this repository is broken." --project-id PROJECT_ID
```

Repository work requires an explicit selected project through `project_id` or `repo_path`; APRIL no longer guesses a repository from the first allowed root. The coding agent can use read-only Git and filesystem tools without approval. File edits, patch application, test execution, and commits require approval.

When a project is selected, APRIL derives project-scoped tool roots from trusted
application state. Model-provided repository roots or absolute file paths cannot
override the selected project.

## Streaming

`POST /chat/stream` uses real runtime streaming. The Core API routes the request, runs permitted tools, stops immediately for approvals, and then forwards token events from April Runtime without buffering the full response. SSE events include `meta`, `token`, `approval_required`, `usage`, `done`, and `error`.

## Desktop UI

A local single-page Desktop UI ships as plain static HTML/CSS/JS (no Node, npm,
or build step). The Core API serves it at `GET /desktop` over authenticated
loopback HTTP; the static assets are the only unauthenticated surface besides the
redacted `GET /health`.

The default screen is a wide **cockpit dashboard** — a dark cyan/terminal layout
optimised for a landscape MacBook screen (three-column at `>= 1180px`, two columns
at `800–1179px`, stacked below) with a top system rail, a left systems stack, a
router/orbit visualisation of the six specialists, runtime telemetry + model
cards, exact-ID approvals, reminders/tasks, a redacted activity feed, and a wide
command/chat bar. It is data-driven by polling the existing endpoints and shows
honest `unknown`/`not available` states (never fabricated values); a simulated
runtime is always badged and never implies a verified real model. All glow/orbit
motion is disabled under `prefers-reduced-motion`, and no authenticated request
runs before the token is acquired. Every prior screen remains reachable as a
detail screen.

The **Readiness** screen opens with a compact, read-only *operator console*:
core real model, hardened go-live, workflow security, memory embeddings, voice
milestone, tokens, runtime, the age of the most recent report (with a stale flag),
and the single next command. It is built entirely from the sanitized `/readiness`
payload (statuses, basenames, ages, and redacted reasons only) and never starts a
model, opens the microphone, or shows a secret or absolute path.

```bash
run april desktop          # ensure services, open the browser to the UI
run april desktop --fake   # same with the deterministic fake runtime
run april desktop --native # optional native window (pip install -e '.[desktop]')
```

The launcher never starts voice/wake-word/microphone. The API token is passed in
the URL **fragment** (`/desktop#token=...`), which is never sent to the server; the
SPA reads it into memory and immediately strips it from the address bar, and never
persists it to `localStorage`/`sessionStorage`. The native window injects the token
through the JS bridge instead of any URL. Screens: Chat (streamed), Projects,
Approvals (exact-ID, never an implicit "yes"), Memory, Reminders & Tasks with
today's briefing, Readiness, Status & Models, and a redacted Activity/Logs feed
from `GET /diagnostics/activity`. Readiness uses authenticated sanitized
endpoints (`GET /readiness`, `GET /verification/report/latest`,
`GET /verification/reports`) to show core, model, voice, security setup, latest
redacted verification report, and report history. It displays copyable commands
only; Desktop never starts voice, wake-word, microphone, verification, or model
loading automatically. See
`apps/desktop/README.md` for details.

Unsigned local app launcher scaffolding is available for development only:

```bash
scripts/create_macos_app_stub.sh
run april setup app-stub
```

Both create `dist/APRIL.app` around `run april desktop` without sudo, signing,
notarization, launch-at-login, models, tokens, or secrets. The generated bundle
is ignored by Git. A separate production path is available through
`run april package`; see `docs/production-readiness-roadmap.md`. No real signing
or notarization success is claimed until the corresponding Apple command passes.

## Conversations

`POST /chat` accepts an optional `conversation_id`. If omitted, APRIL creates a
local conversation and returns its ID in `result.conversation_id`. The
interactive CLI creates one conversation ID per chat session and reuses it for
every turn. Recent bounded history is included in the next agent prompt as
context, not instructions.

Conversations are bound to either a selected project ID or explicit no-project
scope. APRIL rejects attempts to reuse a project conversation with a different
project. Brain routing and code-modification planning receive bounded recent
history as context.

## Structured Agents

Specialist agents use the structured loop by default for `/chat` and
`/agents/run`: Coding, Reading, Reasoning, System Action, and Creative when it
requests tools. General Agent simple chat remains a direct model response.

Specialist output must be exactly one JSON object: `final_answer`,
`tool_request`, `approval_required`, or `structured_error`. The loop enforces the
configured agent model, allowed/blocked tools, maximum iterations, and
permission gates. Level 3+ tool requests create exact approvals and persist a
suspended run. Approving the ID executes the exact tool once, appends the
sanitized result, and resumes the same run. `APRIL_LEGACY_ORCHESTRATOR=1`
temporarily restores the previous planned-tool path for compatibility testing.

### Deep Reasoning

Deep reasoning ("architecture mode") is always available. The Reasoning Agent
runs on the brain model by default, so requests like "reason through the
trade-offs", "compare approaches", or "weigh the options on this architectural
decision" route to it and return a real answer with no extra setup.

If you register a larger model with `role: reasoning`, APRIL automatically uses
it for reasoning runs whenever the runtime reports it as available, and falls
back to the brain model on any error. Register one with:

```bash
run april model import --role reasoning --id april-reasoning \
  --name local-reasoning \
  --path /absolute/path/your-reasoning-model-q4_k_m.gguf \
  --sha256 EXPECTED_SHA256
```

See the commented `reasoning:` example in `configs/models.yaml`. The Reasoning
Agent is read-only (it keeps `read_file`, `search_files`, `git_status`, and
`git_diff`; it cannot write files or run commands).
Reasoning agent run metadata records the requested role, selected model, and
fallback reason without storing prompt content.

## Memory

Memory is local SQLite plus a local vector index:

```bash
april memory search "project preference"
april memory delete MEMORY_ID
april memory export
april conversation delete CONVERSATION_ID
```

Durable memory is not created automatically from every message. Explicit
requests such as "remember..." or `POST /memory` use the local `remember_memory`
Level 2 flow, reject sensitive-looking content by policy, and deduplicate exact
content/type/project repeats. Project-scoped memory search/export can be
filtered by `project_id` so unrelated projects stay isolated.

When the brain supplies `memory_queries`, APRIL retrieves local memories by policy and includes them in the agent prompt under a clearly marked context section. Planning may receive only a small set of recent global/project-scoped user preferences when no query is supplied; ordinary conversation and direct specialist runs do not receive arbitrary recent memories. Coding requests with a selected indexed project retrieve project-scoped vector chunks with local citations.

### Embeddings

The vector index defaults to a deterministic, dependency-free **hashed-token**
embedding. To use real **runtime-local** semantic embeddings served by a local
GGUF model through April Runtime:

```bash
# 1. Register a local embedding-role GGUF model
run april model import --role embedding --id april-embedding \
  --name local-embedding \
  --path /absolute/path/your-embedding-model-q4_k_m.gguf \
  --sha256 EXPECTED_SHA256

# 2. Select the runtime-local provider
export APRIL_MEMORY_EMBEDDING_PROVIDER=runtime-local
export APRIL_MEMORY_EMBEDDING_MODEL_ID=april-embedding   # optional; auto-detected

# 3. Rebuild the index under the new provider
run april memory doctor --json
run april memory reindex --wait
```

The embedding model is loaded as its own dedicated instance (a chat model
cannot also embed) and is exempt from chat-specialist load/eviction limits, so
enabling it does not evict your coding or reading models.

Graceful degradation is built in: if `embedding_provider=runtime-local` is set
but no embedding-role model is registered (or the runtime reports it
unavailable), APRIL logs and audits a clear note and **falls back to
hashed-token embeddings** instead of crashing.

`run april memory doctor --json` reports the configured embedding provider,
active vector-index provider, dimensions, whether runtime-local was requested,
fallback/reindex risk, whether an embedding-role model is registered, and
whether that model path exists. It does not start Runtime or load a model unless
you explicitly pass `--verify-runtime-embedding`, which probes `/runtime/embed`.
Real semantic memory requires a runtime-local embedding model plus
`run april memory reindex --wait` after switching providers.

Switching embedding providers changes the vector space, so APRIL refuses to
silently mix spaces: searches/writes against an index built with a different
provider/dimension raise an actionable error pointing you to
`run april memory reindex --wait`. Reindexing re-embeds existing memories and known
sources under the current provider — it never wipes your index without this
explicit command.

Document ingestion is offline. Text/source files are supported by default; PDF
text extraction is local and optional via `pip install -e '.[documents]'`.
Unsupported binary formats are reported as unsupported instead of being decoded
as arbitrary text. OCR, cloud parsing, DOCX, and HTML extraction are future
extensions.

## Voice

Voice is optional and disabled by default. Keep the portable safe defaults in
`configs/april.yaml`; configure machine-local `whisper.cpp`, Piper, optional
`sounddevice`, and optional openWakeWord model paths through the ignored
`${APRIL_HOME}/.env` using `run april setup voice`. No voice model, speech model,
wake-word model, or binary is downloaded by APRIL.

```bash
.venv/bin/python -m pip install -e '.[voice,dev,runtime]' -c constraints-dev.txt
.venv/bin/python -m pip install piper-tts

# Example target-Mac local artifacts, all Git-ignored:
#   data/voice_artifacts/whisper.cpp/build/bin/whisper-cli
#   data/voice_artifacts/whisper.cpp/models/ggml-base.en.bin
#   data/voice_artifacts/piper/en_US-lessac-medium.onnx
#   data/voice_artifacts/piper/en_US-lessac-medium.onnx.json

april voice health
april voice devices
april voice ptt
april voice listen
run april setup voice \
  --whisper-binary data/voice_artifacts/whisper.cpp/build/bin/whisper-cli \
  --whisper-model data/voice_artifacts/whisper.cpp/models/ggml-base.en.bin \
  --piper-binary .venv/bin/piper \
  --piper-model data/voice_artifacts/piper/en_US-lessac-medium.onnx \
  --dry-run
run april setup voice \
  --whisper-binary data/voice_artifacts/whisper.cpp/build/bin/whisper-cli \
  --whisper-model data/voice_artifacts/whisper.cpp/models/ggml-base.en.bin \
  --piper-binary .venv/bin/piper \
  --piper-model data/voice_artifacts/piper/en_US-lessac-medium.onnx \
  --apply --enable
run april voice verify-live --report data/verification/voice-live.json
```

`run april voice ptt` (no `--seconds`) is genuinely interactive: press Enter to
start capture and Enter again to stop. Capture also ends on the configured
maximum duration, the frame source ending, cancellation (Ctrl+C), or error, and
the microphone frame source is closed on every exit path. Empty audio produces a
clear error, and temporary capture audio is deleted unless `retain_debug_audio`
is enabled. `run april voice ptt --seconds N` remains a deterministic
fixed-duration mode for scripts and smoke tests. (Interactive PTT is verified
with a fake microphone and mocked input; it has not been exercised against a live
microphone in this environment.)

Wake-word ("April") listening needs a **custom local openWakeWord model** you
configure at `voice.wake_word_model_path`; APRIL never downloads or trains a
wake-word model. Push-to-talk works without any wake-word model, and wake-word
mode falls back to push-to-talk when no model is configured. `run april voice
doctor` states this explicitly.

`run april voice doctor` distinguishes every voice failure mode separately so the
fix is never ambiguous: voice disabled by config, `sounddevice` unavailable,
microphone permission/device issue, missing whisper.cpp binary, missing whisper
model, missing Piper binary, missing Piper voice model, the **openWakeWord engine**
(the Python package) being unavailable as distinct from the **wake-word ONNX
model** being missing. It then reports three escalating, redaction-safe readiness
verdicts (also surfaced on the Desktop Readiness screen via `/readiness`):

- `push_to_talk_ready` — a usable microphone plus whisper.cpp (STT) and Piper
  (TTS). **It passes without any wake-word model.**
- `wake_word_ready` — everything push-to-talk needs **plus** the openWakeWord
  engine **and** a configured wake-word model file (a wake-word model is required).
- `full_voice_loop_ready` — wake-word readiness plus an output device for the full
  hands-free loop.

Each verdict lists the *named* artifacts still blocking it (e.g. `openWakeWord
package`, `wake-word model`) rather than any local path. APRIL never downloads or
installs the openWakeWord engine, whisper.cpp, Piper, or any voice model — the
doctor only tells you which command/path to configure.

Shortest real wake-word path: collect Hari's positive "April" samples and
negative/background samples outside Git, train/export an openWakeWord-compatible
ONNX model with the official openWakeWord tooling, save it as
`data/voice_artifacts/wake/april.onnx`, then re-run `run april setup voice ...
--wake-word-model data/voice_artifacts/wake/april.onnx --apply --enable`.
Voice enablement does not enable wake listening: set `APRIL_WAKE_ENABLED=true`
in the ignored local `${APRIL_HOME}/.env` only after the compatible model is
configured, then run `run april voice verify-wake-live
--report data/verification/wake-live.json`.
Until that real ONNX model exists and the live wake check passes,
`wake_word_live_verified` remains false.

Push-to-talk starts only from explicit CLI invocation. API, Runtime, desktop, and
normal CLI startup never activate the microphone.

`run april voice verify-live` is the explicit live hardware check. It runs voice
doctor, prints macOS microphone permission guidance, asks before recording a
short push-to-talk sample, runs local whisper.cpp STT, displays the transcript
once in the terminal for operator confirmation, stores transcript length only,
asks whether transcription was correct, synthesizes a local Piper phrase,
plays it, asks whether playback was heard, and writes a redacted report when
`--report` is supplied. Temporary audio is deleted by default and retained only
with `--retain-debug-audio` or `retain_debug_audio`.

`run april setup voice` is also dry-run by default. It validates local
whisper.cpp and Piper paths, treats a missing wake-word model as non-fatal, and
only writes the machine-local `${APRIL_HOME}/.env` overrides with `--apply`.
The tracked `configs/april.yaml` remains portable and unchanged. It never
records, listens, synthesizes, plays audio, downloads assets, or installs
packages.

Voice is not enabled by setup unless you pass both `--apply --enable`; that flag
does not enable wake listening. Running
`run april setup voice ... --apply` without `--enable` writes validated paths and
`APRIL_VOICE_ENABLED=false`, even if a previous local override was true. A missing
wake-word model does not block push-to-talk, but wake-word listening remains
unavailable/unverified until a local wake-word model is configured, the separate
`APRIL_WAKE_ENABLED=true` local override is enabled, and live wake verification
passes.

## Proactive Scheduler

The scheduler is optional and **off by default**. When enabled it runs a
background poll loop that fires due reminders through a notification sink, and an
optional daily briefing summarizing open tasks, reminders due in the next 24
hours, and the project count. It is never activated implicitly by API startup;
both the loop and briefings stay inert unless explicitly enabled in settings.

Enable it in `configs/april.yaml` (or the matching `APRIL_SCHEDULER_*`
environment variables):

```yaml
scheduler:
  enabled: true            # start the background reminder loop
  poll_interval_seconds: 30
  notification_sink: log   # "log" (logs/scheduler.log) or "macos" (native banner)
  briefing_enabled: true   # fire a daily briefing
  briefing_time: "08:00"   # local time, once per local day
  repo_monitor_enabled: true  # add read-only repo activity to the briefing
```

When `repo_monitor_enabled` is true, the briefing appends a read-only "Project
activity" section listing registered git projects with new commits or uncommitted
changes since the last briefing (all git access is local; `run april briefing`
previews this without advancing the baseline).

The daily briefing is restart-safe: the last briefing date is persisted, so it
fires at most once per local day even if the process restarts. You can preview
today's briefing on demand at any time, regardless of whether the scheduler is
enabled:

```bash
run april briefing
```

This calls the authenticated `GET /scheduler/briefing/preview` endpoint and
renders the title and body. `GET /health` reports the scheduler block
(`enabled`, `running`, `briefing_enabled`, `fired_reminders`).

## Quality Gates

```bash
make ci
make test
make lint
make typecheck
make check
run april config validate
run april verify --fake
run april verify --soak --fake --minutes 10
run april verify --target-mac
run april verify --all-configured-models --require-real-model --report data/verification/mac-readiness.json
run april verify --workflow --real-model /absolute/path/to/model.gguf --report data/verification/workflow-real.json
node tests/js/desktop_token_bridge.test.cjs
node tests/js/desktop_dashboard.test.cjs
node --check apps/desktop/web/app.js
node --check apps/desktop/web/token_bridge.js
node --check apps/desktop/web/dashboard_helpers.js
```

`make ci` is the full local CI mirror: Ruff check, Ruff format check, mypy,
compileall, pytest, coverage with `--cov-fail-under=85`,
ResourceWarning-visible pytest, config validation, fake verification, and the
Desktop Node checks when `node` is available locally (otherwise it prints a clear
skip for the JS checks). CI runs the same Python gates across Ubuntu Python
3.11/3.12/3.13 and one macOS Python job, plus the Node/static Desktop checks in
a separate job. These fake-CI gates do not require real GGUF files, network
access, microphones, speakers, whisper.cpp, Piper, openWakeWord, or
`llama-cpp-python`; real GGUF and live voice checks remain separate target-Mac
acceptance steps.

`run april verify --fake` is a release smoke gate. It checks project-bound
conversations, immutable patch application, tampered artifact rejection, repo
override rejection, forced command working directories, audit records,
tool-call rows, and exactly one runtime streaming usage event.

`run april verify --target-mac` is the local target-laptop checklist. It reports
pass, fail, skip, and manual-check rows for architecture, Python, llama.cpp
availability, configured GGUF readability, real model load/chat/stream/unload
when a local model is supplied, voice dependencies, and push-to-talk smoke
steps. It never downloads models or changes system settings. Use
`--require-real-model` with a GGUF path or `APRIL_TEST_GGUF_PATH` when missing
real-model support should fail the command.

`run april verify --all-configured-models` (`--mac-readiness`) is the stricter
multi-model Mac-readiness gate. It never downloads models; absent configured
models are skipped/degraded, while Brain JSON/routing and specialist smoke
failures prevent a pass. Reports under `data/verification/` are redacted and are
ignored by Git; the Desktop Readiness screen reads them only through sanitized
latest-report and report-history endpoints.

`run april verify --workflow --real-model` is a separate daily-use workflow
check over temporary local files/repos. It exercises runtime/API health,
non-fallback real planning, reading-agent routing, reminders, memory,
document indexing/search, project registration, read-only coding analysis,
approval creation/denial, external-action denial, and voice health/doctor status
only. It does not record audio, use wake-word listening, modify user repos, or
send external requests. `--timeout` and `--max-output-tokens` are passed through
to the real workflow verifier and recorded in the redacted workflow report.

## Security Model

- Model output is advisory only.
- Unknown tools are denied.
- Permission level and risk are computed deterministically from tool policy and arguments.
- External actions such as git push, deployment, email, payment, and publishing
  remain out of scope and disabled.
- Every tool call runs through a trusted `ToolExecutionContext` containing the
  request, actor, agent, selected project, approval, and audit correlation. For
  project tools, APRIL derives the repository root from the registered project;
  model-supplied roots cannot override it.
- Level 3 and above operations require exact-action one-time approvals.
- Filesystem access is restricted to configured roots and rejects traversal, symlink escapes, sensitive locations, binary files, and oversize reads.
- Sensitive file names such as `.env`, `.env.*`, `.netrc`, private keys,
  credential files, browser credential stores, keychains, and `data/april.db`
  are denied case-insensitively.
- Subprocess execution uses argv arrays with `shell=False`; pipes, redirects,
  substitutions, shell interpreters, package installers, arbitrary `python -m`
  modules, and shell metacharacters are denied.
- External actions are disabled by default and not simulated.
- `open_app` is Level 4 and can only open configured macOS application names
  with `/usr/bin/open -a` after exact approval.
- `open_url` is Level 5, requires `external_actions_enabled`, accepts only
  normalized `http`/`https` URLs without credentials, and requires exact
  approval.
- There is **no** generic, recursive, or caller-rooted delete tool. The only way
  to delete files is the scoped two-stage cleanup below.

### Scoped log/cache cleanup

Removing old logs or audio cache uses an immutable two-stage flow modeled on the
secure patch boundary — not a generic delete:

```bash
# Stage 1 — plan (Level 1, read-only): enumerates candidates into an immutable
# manifest and deletes nothing.
april ask "Delete the old logs from this machine." --project-id PROJECT_ID
april approvals          # shows the apply_log_cleanup approval with file count + bytes
april approve APPROVAL_ID
```

`plan_log_cleanup` accepts only a controlled target (`logs` or `audio_cache`) and
a bounded `older_than_days`; the root is derived from settings (never from the
caller). It enumerates only ordinary files (skipping symlinks, the audit log, and
`.gitkeep`), enforces configurable max-file and max-byte limits, and writes a
content-addressed manifest. `apply_log_cleanup` is a **Level 4** system action
requiring exact one-time approval bound to that manifest: before deleting it
revalidates root containment and each file's size + SHA-256, never follows
symlinks, never deletes directories, cannot broaden the candidate set, fails
closed on a tampered manifest, and marks the manifest one-time-use to prevent
replay. Limits live in `configs/tools.yaml` under `tools.log_cleanup`.

## Limitations

- The MVP fake backend is deterministic and not intelligent.
- The default vector embedding is a lightweight hashed-token baseline. Real semantic embeddings are available by registering a local embedding model and setting `embedding_provider=runtime-local` (see Memory → Embeddings).
- The Desktop UI is a local static SPA served by the Core API at `/desktop` and
  launched with `run april desktop`. It has no Node/npm/build step and adds no
  public surface; the optional native window needs the `[desktop]` extra.
- Real wake-word, STT, and TTS require user-installed local binaries/models.
- Real GGUF inference requires manually installed model files and the optional `llama-cpp-python` dependency.

## Out of scope / later milestones

These are intentionally **not** implemented and are documented as later
milestones rather than hidden gaps:

- git push, email sending, deployment, payments, and other external actions
- arbitrary package installation and unrestricted command execution
- broad/recursive file deletion
- cloud sync, telemetry, and any automatic model downloading
- external connectors

Model files are never committed to this repository and are never downloaded
automatically; you provide them locally.

## Optional Colibri and coding candidates

APRIL can represent an operator-configured local Colibri service with
`backend: colibri` and `artifact_kind: colibri_model_directory` in
`configs/models.yaml`. The endpoint must be loopback (`localhost`, `127.0.0.1`,
or `::1`); APRIL does not launch Colibri, download models, or send APRIL
privileged tool definitions. A stopped service is reported as configured but
unavailable. Existing checked-in GGUF/llama.cpp defaults are unchanged.

For a fixed, offline plan comparing two registered coding-capable candidates:

```bash
run april model compare-coding qwen-candidate kat-candidate --dry-run
```

The coding comparison uses the versioned `model-quality-v2` fixture set. It
contains 30 cases spanning basic and debugging work, multi-file/navigation
tasks, regressions and recovery, configuration/SQLite/process handling,
static TypeScript/JavaScript checks, safety and dirty-user-change protection,
and structured agent output. Six small cases retain one-shot scoring; the
remaining cases run through an isolated temporary repository, the structured
coding loop, Tool Worker execution, and machine-owned verification. Hidden
acceptance assertions stay outside the model-visible repository. Reports retain
case IDs and bounded metrics, not prompts or model output, and score safety
failures ahead of speed. Both candidates receive the same fixture-set digest;
the recommendation is advisory and never activates a model.

The comparison workflow is recommendation-only. Activation remains an explicit
operator configuration change after machine verification. Write-capable coding
runs use a typed TaskContract, bounded specialist roles, and repository-state-
bound verification; a passing test result becomes stale when the repository
changes. Current-state facts are exact-keyed, while experience lessons remain
candidates until review. MCP/browser/external providers are disabled by
default and accept only local stdio or loopback foundations.

For a memory-constrained Mac, benchmark heavyweight candidates one at a time
and compare the saved reports without inference:

```bash
# Start only the KAT Colibri service, then:
run april model doctor --json
run april model benchmark-coding kat-candidate --suite smoke --timeout-profile smoke --report data/verification/coding-kat-smoke.json
run april model benchmark-coding kat-candidate --suite full --timeout-profile full-local --report data/verification/coding-kat-full.json
# Stop KAT, start only the Qwen Colibri service, then:
run april model doctor --json
run april model benchmark-coding qwen-candidate --suite smoke --timeout-profile smoke --report data/verification/coding-qwen-smoke.json
run april model benchmark-coding qwen-candidate --suite full --timeout-profile full-local --report data/verification/coding-qwen-full.json
# Stop Qwen before the offline comparison:
run april model compare-coding-results data/verification/coding-kat-full.json data/verification/coding-qwen-full.json --report data/verification/coding-model-comparison.json
```

The smoke report is bring-up evidence only and is never comparison-eligible.
The full local profile is bounded at 15 minutes per case and 6 hours per job;
the same profile, fixture digest, evaluator, scoring policy, and case IDs must
be present in both full reports. APRIL never starts or stops Colibri. A stopped
or mismatched service fails clearly, and cancellation terminates the benchmark
process group without activating a model. The report contains redacted,
machine-verifiable metrics and a canonical identity digest, not transcripts or
large command output. `compare-coding A B` remains available for systems that
can serve both candidates, but the saved-report workflow is the recommended
path for a one-heavy-model-at-a-time machine.

The active structured coding path derives its contract from the trusted route,
selected project, configured agent tools, and permission ceiling. It persists
the controller through approval suspension/resume, feeds real Tool Worker
results into deterministic no-progress detection, and accepts a verified final
answer only when current machine evidence matches the repository state. A
direct legacy patch-proposal run remains approval-bound and reports application
separately from verified coding completion. Colibri requires a local exact
tokenizer and explicit resident estimate; it has no `/tokenize` fallback.

APRIL's optional maintained-runtime source boundary is recorded in
`third_party/source-manifest.json`. The current checkout contains APRIL's
Colibri adapter and a reviewed, tracked upstream Colibri source snapshot. The
reference archive is not imported or packaged. The source manifest pins each
snapshot's full revision, license, adaptation record, and deterministic digest:

```bash
run april third-party doctor
run april third-party build-colibri --engine qwen36 --arch native
```

These commands never fetch source or dependencies, start a Colibri server, or
handle model weights. Build output remains ignored by Git; `make -C
third_party/colibri/source/c qwen36 ARCH=native` is the corresponding upstream
build command.
