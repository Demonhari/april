# APRIL assistant UI — backend contracts

Status: **frontend implemented on `feat/assistant-ui`; every contract below is
consumed by `apps/desktop/web/` and degrades gracefully while missing.**
Backend owner: OpenAI/Codex. Frontend owner: Claude.

The redesigned desktop (`/desktop/`) and browser companion talk to Core only.
Core remains the single authority for meaning, permissions, approvals, work
state and evidence. The frontend never computes a permission level, never
parses intents, and never shows a provider as working unless Core says it was
verified.

The classic desktop stays available at `/desktop/classic/` until Phase 7.

## 0. Rules that apply to every contract

- All routes require the existing Core bearer token (`require_bearer_token`).
- Hosted-only: no route may load a local model, start whisper.cpp, Piper,
  openWakeWord or llama-cpp. Model access goes through the `hosted` April
  Runtime backend (G1) using `services/tri_triag` policy and providers.
- No silent paid fallback. A paid lane is used only when its consent flag is
  true and the spend cap (G11) allows it.
- Errors use the existing `{"error": {"code": str, "message": str}}` envelope.
  The frontend keys off `code`; codes listed below are stable.
- Secrets are write-only. No response ever contains a key, token or OAuth
  credential.
- Update `AGENTS.md` first: replace the local-first runtime rules with the
  hosted-only rules above while keeping every security rule.

## 1. Discovery — `GET /capabilities` (G14)

The frontend calls this once after authentication. A 404 means "old Core";
every feature flag is then treated as `false` and fallbacks are used.

```json
{
  "version": 1,
  "features": {
    "chat_origin": true,
    "conversations": true,
    "active_project": true,
    "work": true,
    "events": true,
    "connections": true,
    "speech": {"transcribe": true, "speak": false},
    "usage": true,
    "hosted_readiness": true,
    "actions": true
  },
  "capabilities": [
    {
      "id": "reminders.create",
      "title": "Create a reminder",
      "examples": ["remind me tomorrow at 9 to call Arun"],
      "params": {"type": "object", "properties": {"content": {"type": "string"}, "due_at": {"type": "string", "format": "date-time"}}, "required": ["content"]},
      "effect": "write",
      "confirmation": "undo_card",
      "voice_policy": "allowed",
      "progress": "inline",
      "surfaces": ["desktop", "web", "android"],
      "availability": "ready",
      "availability_reason": null
    }
  ]
}
```

- `effect`: `read | write | external | navigate`.
- `confirmation`: `none | undo_card | confirm_card | exact_approval`.
- `voice_policy`: `allowed | opens_card | gesture_required`.
- `availability`: `ready | needs_connection | needs_project | not_on_this_surface | backend_missing`.
- Permission levels are **not** part of the descriptor; they come from the
  permission engine at invocation time.
- The registry must contain every row of the capability map in the redesign
  proposal; `tests/fixtures/ui_capabilities.yaml` (Phase 0) is the source.

## 2. Actions — `POST /actions/invoke` (G14)

Used by buttons and cards. Same handlers and permission engine as chat.

Request: `{"capability": "reminders.cancel", "params": {...}, "conversation_id": "...", "project_id": null, "origin": "ui"}`

Response (200):

```json
{"status": "completed", "result": {}, "evidence": {"kind": "reminder", "id": "r_123"}}
{"status": "pending_approval", "approval": {"...": "ApprovalRecord"}}
{"status": "needs_input", "param": "due_at", "question": "When should I remind you?"}
{"status": "started", "work_id": "w_123"}
{"status": "failed", "reason": "connection_required", "message": "...", "recovery": [{"capability": "connections.open", "label": "Connect Claude", "params": {}}]}
```

`origin` is one of `ui | text | voice`. `approvals.approve` is refused for
`voice` and `wake`.

## 3. Chat — `POST /chat/stream` (G15 + new events)

Request gains one optional field: `"origin": "text" | "voice"` (default
`text`). `origin=voice` must produce the same `RequestContext.from_origin("voice")`
as `/voice/input`. Until `features.chat_origin` is true, the frontend sends
voice turns to the existing non-streaming `POST /voice/input`.

Existing SSE frames are unchanged: `event: <name>\ndata: {"request_id", "event", "payload"}`.
New events:

| event | payload |
| --- | --- |
| `action_proposed` | `{capability, params, confirmation}` |
| `action_needs_input` | `{capability, param, question}` |
| `action_started` | `{work_id, capability, title}` |
| `action_progress` | `{work_id, stage, detail?}` |
| `action_completed` | `{capability, evidence: {kind, id?, summary?}}` |
| `action_failed` | `{capability, reason, message, recovery: [{capability, label, params}]}` |
| `ui_open` | `{target}` — one of `settings`, `settings/<section>`, `drawer/conversations`, `drawer/projects`, `drawer/inbox`, `review/<developer_task_id>` |
| `connection_changed` | `{lane, state}` |

`error` events add stable codes the UI explains: `connection_required`,
`paid_consent_required`, `spend_cap_reached`, `provider_timeout`,
`provider_unavailable`.

Navigation phrases ("open settings", "show my memory", "show pending
approvals", "open my Swico project") are resolved by Core's deterministic
router **without a model call** and returned as `ui_open` (plus
`action_completed` for `projects.switch`).

**Approval origin guard:** in `services/brain/orchestration/context_flow.py`,
refuse `approve_action` when `request_context.origin in {"voice", "wake"}`
with a final message telling the user to tap Approve. `reject_action` stays
allowed from every origin.

## 4. Conversations (G3) and active project (G4)

```
GET /conversations?limit=30&cursor=<opaque>
→ {"conversations": [{"id", "title", "project_id", "updated_at", "message_count"}], "next_cursor": null}

GET /conversations/{id}/messages?limit=200
→ {"conversation": {"id", "title", "project_id"}, "messages": [{"id", "role": "user|assistant", "content", "created_at", "origin": "text|voice|null"}]}

DELETE /conversations/{id}      (exists)

GET /session/active-project      → {"project_id": "p_1" | null}
PUT /session/active-project      {"project_id": "p_1" | null} → same shape
```

Titles: first user message truncated to 60 characters is acceptable; no model
call required. Tool messages and system prompts are never returned.

## 5. Work (G2) and events (G13)

One read model over hosted TRI-TRIAG runs, developer proposals and background
jobs. Stores stay separate.

```
GET /work?filter=active|attention|recent&limit=50
→ {"items": [Work]}
GET /work/{id}            → Work (with "trace": [{stage, outcome, detail}] redacted like today)
POST /work                {"kind": "chat|research|frontend|backend|fullstack", "brief", "developer": false, "ask_second_opinion": false, "use_free_helper": false, "project_id": null} → Work (202)
POST /work/{id}/cancel    → Work
POST /work/{id}/resume    → Work (409 if not resumable)
```

```json
{
  "id": "hosted:9f1c…",
  "source": "hosted | developer | job",
  "source_id": "9f1c…",
  "title": "Propose a fix for the wake crash",
  "state": "queued | running | waiting_for_you | waiting_for_provider | completed | failed | cancelled | interrupted",
  "stages": [{"name": "Claude plan", "state": "done | running | pending | failed | skipped"}],
  "created_at": "…", "updated_at": "…",
  "error": {"code": "connection_required", "message": "ChatGPT plan is not connected."},
  "evidence": [{"kind": "tool_receipt | job | patch_sha256", "id": "…"}],
  "recovery": [{"capability": "work.resume", "label": "Resume", "params": {"id": "…"}}],
  "review_id": "developer task id when a review is ready, else null"
}
```

`work.explain_failure` is a chat capability: Claude summarises the stored
`error` + `trace` of the most recent failed Work. No new endpoint needed
beyond `GET /work/{id}`.

```
GET /events   (text/event-stream, authenticated)
event: approval_changed   data: {"id"}
event: work_changed       data: {"id", "state"}
event: reminder_due       data: {"id"}
event: connection_changed data: {"lane", "state"}
event: heartbeat          data: {}          (every 25 s)
```

The frontend refetches the named resource; payloads carry ids only.

## 6. Connections (G1, G10)

```
GET /connections
→ {
    "paid_api_allowed": false,
    "lanes": [
      {"id": "claude_api", "label": "Claude", "scope": "chat", "state": "connected | not_connected | needs_attention | disabled",
       "paid": true, "detail": "API key stored in Keychain", "model": "…", "verified_at": "2026-11-02T18:00:00Z"}
    ]
  }
```

Lane ids: `claude_api`, `claude_code_cli`, `openai_chatgpt_plan`, `codex_cli`,
`openai_api`, `free_helper`, `speech_stt`, `speech_tts`. `verified_at` is set
only after a real call succeeded; configuration alone never sets it.

```
PUT    /connections/{lane}/credential   {"secret": "…", "model": "…"}  → 204   (Keychain via existing credential store)
DELETE /connections/{lane}/credential                                    → 204
POST   /connections/{lane}/verify                                       → lane object
PUT    /connections/paid-consent        {"allowed": true}                → {"paid_api_allowed": true}
POST   /connections/chatgpt/start       {"returning": false}             → {"authorization_url"}
GET    /connections/chatgpt/models                                       → {"models": [{"slug", "label"}]}
PUT    /connections/chatgpt/model       {"model": "slug"}                → lane object
```

The OAuth callback moves to Core's port (`/auth/callback`), keeping PKCE,
state, nonce and the scope check from `services/tri_triag/chatgpt_signin.py`.

## 7. Speech (G7)

```
POST /voice/transcribe   Content-Type: audio/wav, ≤ 1,000,000 bytes, 16 kHz mono PCM
→ {"text": "…", "provider": "cloudflare"}
409 {"error": {"code": "speech_not_configured"}}   413 when too large

POST /voice/speak        {"text": "…", "voice": "id|null"}  → audio/mpeg or audio/wav
409 {"error": {"code": "speech_not_configured"}}

GET  /voice/voices       → {"voices": [{"id", "label"}], "selected": "id|null"}
PUT  /voice/settings     {"voice": "id"} → same shape as GET
```

Audio is never written to disk unless `voice.retain_debug_audio` is true.
STT may reuse `services/april_runtime/cloudflare_backend.CloudflareClient.transcribe`.
No local speech model may be started on any path.

## 8. Usage and spend (G11)

```
GET /usage?period=day|week|month
→ {"period": "week", "lanes": [{"lane": "claude_api", "label": "Claude API", "paid": true, "requests": 12, "input_tokens": 9000, "output_tokens": 4000, "cost_usd": 0.42}],
   "limits": {"daily_usd": 2.0, "monthly_usd": 20.0}}
PUT /usage/limits {"daily_usd": 2.0, "monthly_usd": 20.0} → limits
```

`cost_usd` is `null` when the provider did not report enough to compute it;
the UI shows "not reported", never an estimate. Limits are enforced before a
paid request is sent (`spend_cap_reached`).

## 9. Hosted readiness (G12)

```
GET /readiness?profile=hosted
→ {"checks": [{"id": "claude", "label": "Claude connection", "status": "ok | warning | fail | not_configured", "detail": "…"}]}
```

No GGUF, llama-cpp, whisper or Piper checks in this profile.

## 10. Smaller contracts

```
PATCH /projects/{id}     {"name"?, "frontend_dir"?, "backend_dir"?, "default_branch"?}   (G5)
PATCH /reminders/{id}    {"content"?, "due_at"?}                                        (G6)
```

`create_reminder` must receive a structured `due_at` (ISO 8601 with offset,
user timezone `Europe/London` by default) when the user states a time; the
fallback router must stop storing the whole sentence as the content.

## 11. Phone gateway (G16)

After review, add to `services/cloud/server.py` `safe_paths["GET"]`:
`capabilities`, `conversations`, `conversations/[A-Za-z0-9_-]+/messages`,
`work`, `connections`, `usage`. Do not expose `/tools/approve`, `/developer/*`
or credential routes to the phone.

## Frontend fallbacks while a contract is missing

| Missing | Frontend behaviour |
| --- | --- |
| `/capabilities` | All features false; buttons call existing endpoints directly |
| `chat_origin` | Voice turns go to `POST /voice/input` (non-streaming) |
| conversations | Session-only history in memory, with a "saved history needs Core support" note |
| active_project | Active project kept in memory for this window |
| work | Work list built from `/developer/tasks` and `/jobs` |
| events | Polls `/approvals` (10 s) and work (15 s); pauses when hidden |
| connections | Shows Developer CLI status from `/developer/status`; Connect buttons explain what is missing |
| speech | Mic button explains "Voice needs a speech provider" |
| usage, hosted_readiness | Section says "Not available in this Core version" |
