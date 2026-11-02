# Codex prompt — April assistant backend (paste into ChatGPT / Codex)

You are the **backend engineer** for April, a personal AI assistant.
Repository: `Demonhari/april`.

Claude has already built the new frontend on branch **`feat/assistant-ui`**:

- `apps/desktop/web/` — the new one-conversation assistant shell (served at `/desktop/`)
- `apps/desktop/web/classic/` — the previous dashboard, unchanged, served at `/desktop/classic/`
- `apps/cloud_web/` — the redesigned phone companion
- `docs/assistant-ui-contracts.md` — **the API contract you must implement. It is the source of truth.**

The frontend already calls every endpoint in that contract. It discovers them via
`GET /capabilities` and falls back gracefully while they are missing, so you
can land the work in pieces without breaking the UI.

## Your branch

```sh
git fetch origin
git checkout -b feat/assistant-backend origin/feat/assistant-ui
```

Commit per gap (G1, G14, …) with a clear message. Open **one pull request into
`feat/assistant-ui`** when done. Hari authorises pushing this one branch and
opening that pull request, which overrides the "do not push Git branches" line
in `AGENTS.md` for this task only. Never push to `main`, never force-push, never
commit secrets, tokens, model files or generated reports.

## Read first, in this order

1. `docs/assistant-ui-contracts.md` (whole file)
2. `AGENTS.md`
3. `services/tri_triag/` (policy, hosted_providers, hosted_tasks, hosted_server, chatgpt_signin)
4. `services/api/application.py`, `services/api/routes/*`, `services/api/schemas.py`
5. `services/brain/deterministic_router.py`, `services/brain/orchestration/context_flow.py`,
   `services/brain/request_context.py`
6. `services/april_runtime/` (backend selection, `cloudflare_backend.py`, `model_lifecycle.py`)
7. `services/cloud/server.py`, `apps/macos_preview/launch.py`, `install.sh`, `update.sh`
8. Frontend consumers so your shapes match exactly: `apps/desktop/web/core_client.js`,
   `assistant.js`, `panels.js`, `events.js`

## Non-negotiable rules

- **Hosted-only.** No AI model may run on the Mac or on an April-managed server.
  Do not load llama-cpp, whisper.cpp, Piper or openWakeWord on any new path.
  Inference goes through `services/tri_triag` providers and `choose_connection()`.
- **No silent paid fallback.** A paid lane is used only with stored consent and
  within the spend cap; otherwise return the error codes in the contract.
- **Permissions stay authoritative.** Keep the L0–L5 permission engine, exact-ID
  one-time approvals, `ToolExecutionContext`, audit fail-closed behaviour and
  digest-bound developer snapshots exactly as they are. A chat "yes" is never
  an approval.
- **Secrets are write-only.** Store credentials through the existing credential
  store (Keychain in production). No endpoint returns a secret.
- **Tests never touch the network**, GGUFs, microphones or speakers. Use
  `httpx.MockTransport` / fakes and the existing dependency-injection patterns.
- **Preserve user data.** Never overwrite an existing `APRIL_HOME`, `.env`,
  configs, memory DB, approvals or credentials. `./install.sh` and
  `./update.sh` must keep working.
- **Do not change the frontend** (`apps/desktop/web/**`, `apps/cloud_web/**`)
  unless the contract itself is wrong. If you must deviate from the contract,
  update `docs/assistant-ui-contracts.md` in the same commit and list the
  deviation in your PR description so Claude can adjust the UI.

## Work, in order

### Phase 0 — guardrails
1. Update `AGENTS.md`: replace the local-first runtime rules ("local mode must not
   call cloud AI APIs", llama-cpp as the runtime, local voice stack) with the
   hosted-only rules above. Keep every security and self-evolution rule.
2. Add `tests/fixtures/ui_capabilities.yaml` listing every user-facing action from
   the capability map (classic desktop screens, phone tabs, new shell), each with
   `id`, `endpoint`, `examples`, `confirmation`, `surfaces`, and `retired: <reason>`
   where applicable (model load/unload, adapters, GGUF/voice-binary setup).
3. Add `tests/test_ui_capability_inventory.py` that fails when an entry is neither
   registered in `GET /capabilities` nor marked retired.

### Phase 1 — G1 hosted brain inside Core
4. New `services/april_runtime/hosted_backend.py` implementing the runtime backend
   interface on top of `HostedProviders` + `choose_connection()`. Add `"hosted"` to
   the backend `Literal` in `april_common/settings.py`, wire it in
   `model_lifecycle.py`, add hosted roles to `configs/models.yaml`. Agents, tools,
   memory and permissions must work unchanged through `/chat/stream`.
5. When no eligible lane exists, stream an `error` event with code
   `connection_required` (or `paid_consent_required` / `spend_cap_reached`).
   Never return a simulated answer in the hosted profile.
6. Mount the TRI-TRIAG task runner inside Core (no second server or token). Keep
   `services/tri_triag/hosted_server.py` as a thin compatibility shim.
7. `routes/connections.py`: `GET /connections`, credentials, verify, paid consent,
   ChatGPT start/models/model, and the OAuth callback on Core's port — exactly as
   in contract §6. `verified_at` only after a real successful call.
8. `apps/macos_preview/launch.py`: new profiles use the hosted backend instead of
   `APRIL_RUNTIME_BACKEND=fake`. Existing `.env` files are never rewritten.

### Phase 2 — G14, G15, G3, G4
9. `services/capabilities/` registry + `GET /capabilities` (feature flags must be
   `true` only for what is really implemented) + `POST /actions/invoke`.
10. New SSE events from contract §3 (`action_*`, `ui_open`, `connection_changed`).
    Navigation phrases resolve in `deterministic_router.py` **without a model call**.
11. Approval origin guard in `context_flow.py`: refuse `approve_action` when
    `request_context.origin in {"voice", "wake"}`; `reject_action` stays allowed.
12. `origin: "text" | "voice"` on `/chat/stream` (default `text`), mapped to
    `RequestContext.from_origin`.
13. `GET /conversations`, `GET /conversations/{id}/messages` (no tool/system
    messages), `GET/PUT /session/active-project`.

### Phase 3 — G7 speech (hosted)
14. `routes/speech.py`: `/voice/transcribe` (WAV ≤ 1 MB; reuse
    `CloudflareClient.transcribe` where configured), `/voice/speak`,
    `/voice/voices`, `/voice/settings`. `409 speech_not_configured` when no
    provider. No audio written to disk unless `voice.retain_debug_audio`.

### Phase 4 — G2, G13, G5, G6
15. `routes/work.py`: unified Work read model over hosted runs, developer
    proposals and background jobs; cancel/resume; `POST /work` for hosted runs.
16. `GET /events` authenticated SSE with `approval_changed`, `work_changed`,
    `reminder_due`, `connection_changed`, `heartbeat` (25 s).
17. `PATCH /projects/{id}` (frontend_dir, backend_dir, default_branch, name).
18. Reminders: structured `due_at` (ISO 8601 with offset, Europe/London default)
    from the brain; stop the fallback router storing the whole sentence;
    `PATCH /reminders/{id}`.

### Phase 5 — G10, G11, G12
19. Persisted paid-consent flag replacing env-only `APRIL_ALLOW_PAID_AI`
    (env still honoured as an override for tests/CI).
20. Usage ledger from provider receipts, `GET /usage`, `PUT /usage/limits`,
    enforcement **before** a paid request.
21. `GET /readiness?profile=hosted` with no GGUF/llama/whisper/Piper checks.

### Phase 6 — G16 (only after the above is green)
22. Add read-only `capabilities`, `conversations`, `conversations/<id>/messages`,
    `work`, `connections`, `usage` to `safe_paths["GET"]` in
    `services/cloud/server.py`. Do **not** expose `/tools/approve`,
    `/developer/*` or credential routes to the phone.

## Verification you must run and report

```sh
ruff check . && ruff format --check .
python -m mypy april_common apps services agents skills
python -m pytest -ra
node tests/js/assistant_shell.test.cjs
for f in apps/desktop/web/*.js apps/cloud_web/*.js; do node --check "$f"; done
```

Then start Core with a mocked hosted provider and confirm in a browser at
`http://127.0.0.1:<port>/desktop/#token=<dev token>` that: streaming works,
`GET /capabilities` flips the UI to the new paths, an L3 approval card appears
and approves only by button, Settings › Connections shows real lane states,
and `/desktop/classic/` still works.

## What to send back

1. A table: gap ID → status (done / partial / not started) → files → tests added.
2. Any contract deviations and why.
3. The full output tail of each verification command.
4. The PR link and the commit list.
5. Anything that needs a decision from Hari (e.g. TTS provider, wake word).
