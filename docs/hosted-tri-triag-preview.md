# APRIL hosted-only TRI-TRIAG preview: operator runbook

**Implementation status (November 2, 2026):** Code is on the feature branch,
not merged or deployed. This preview is a separate, local-only FastAPI service;
it does not yet replace the legacy APRIL dashboard, memory API, installer, or
CLI `april start`. Current tasks produce **proposals, not file changes**.

The preview supports the requested architecture without running any model on
the Mac or on an APRIL-managed server. All learned inference is supplied by
external providers. The only locally running processes are ordinary app code,
authorized official CLI clients, SQLite, and optionally a FreeLLMAPI gateway
(which forwards to third-party hosted models).

## 1. Install the preview dependencies

From a checkout of `feat/april-tri-triag-hosted-contracts`:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[hosted,dev]'
bash start-hosted.sh
```

No models, weights, GPU drivers, Whisper, llama.cpp, or runtime inference
packages are installed by this command. The script creates a private owner
token at `~/.config/april/hosted-owner.token` with mode 0600. The owner token
must not be pasted into issues, screenshots, prompts, or logs.

To query an authenticated route from a separate terminal:

```sh
TOKEN="$(cat ~/.config/april/hosted-owner.token)"
curl -fsS -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:8792/hosted/status
```

**First-run model connections remain unconfigured.** APRIL starts and stores
tasks, but inference-dependent tasks enter a waiting/failed state until a
provider connection is authorized.

## 2. Connect the Claude brain

APRIL uses Claude for every initial plan and for frontend work.

For general tasks, select a Claude API model that your account supports and
explicitly permit paid APIs:

```sh
export APRIL_ALLOW_PAID_AI=1
export ANTHROPIC_API_KEY='your-key-from-a-secret-store'
export APRIL_CLAUDE_MODEL='your-approved-claude-model'
bash start-hosted.sh
```

These environment examples are illustrative. Keep real credentials out of Git
and shell history. Do not enable the paid-API flag unless you accept possible
provider charges. APRIL does **not** silently switch from a subscription lane
to a paid API.

For personal development tasks only, the existing reviewed Claude Code and
Codex CLI adapters can use your signed-in CLI subscriptions:

```sh
export APRIL_PERSONAL_CLI_ENABLED=1
bash start-hosted.sh
```

Call `POST /hosted/tasks` with `"developer":true` to use eligible CLI lanes.
The official CLIs and their existing authentication status checks remain
responsible for subscription validity and usage limits. APRIL does not export
or reuse the CLIs' OAuth tokens in its API gateway. Do not run these local
personal CLI lanes from the cloud coordinator.

## 3. Sign in with ChatGPT officially

With the API started:

```sh
curl -sS -X POST -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"returning":false}' \
  http://127.0.0.1:8792/hosted/chatgpt/start
```

Open the returned `authorization_url` in your ordinary browser. The flow
uses OpenAI's public dynamic-client registration, loopback callback, PKCE,
state, nonce, verified ID token and explicit
`chatgpt.tokens.use.direct` permission. Credentials are stored in owner-only
files under the configured APRIL_HOME. They must be kept private.

After consent, inspect the account's *actual* available models:

```sh
curl -sS -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:8792/hosted/chatgpt/models
```

Choose one returned `slug` and set `APRIL_CHATGPT_MODEL` before launching
the next task. Returning sign-in uses the issued OAuth client ID, not
`dynamic_agent_client`.

The ChatGPT plan connection is a **Responses API connection**, not a scraper
for browser chats. It is limited by your account's plan and current feature
allowances. Its official preview requires `store=false`, `stream=true`,
and `response.completed`. It does not provide speech recognition or
synthesis. A failed or interrupted stream does not count as a completed task.
Plan exhaustion never activates a paid OpenAI API key automatically.

For separately authorized paid API use, set `OPENAI_API_KEY`,
`APRIL_OPENAI_MODEL`, and `APRIL_ALLOW_PAID_AI=1` explicitly.

## 4. Configure FreeLLMAPI for maximum eligible free capacity

FreeLLMAPI is an optional **helper** rather than the Claude brain or the
OpenAI backend owner. It can prepare background notes before Claude plans,
reducing some repeated explanation, but it may also incur extra requests
and does not guarantee a reduction in Claude usage.

Run the upstream FreeLLMAPI gateway with only accounts/models whose free
tiers and applicable terms you have reviewed. Define a free-only profile
(e.g. `auto:april-free`) inside that gateway and configure explicit allowed
`x-routed-via` identities.

```sh
export APRIL_FREE_POOL_CONFIRMED=1
export APRIL_FREE_LLM_URL='http://127.0.0.1:3001/v1'
export APRIL_FREE_LLM_KEY='your-gateway-key'
export APRIL_FREE_MODEL='auto:april-free'
export APRIL_FREE_ALLOWED_ROUTES='provider-a/model-x,provider-b/model-y'
```

Set the task's `use_free_helper` to true to request the helper. The preview
does not trust its catalog as proof of a free route: it checks the actual
`x-routed-via` response against the allowlist, records it as evidence, and
rejects an unexpected route. **This checks identity after the request, not
upstream billing before it.** A genuinely no-extra-charge configuration must
also be enforced at each provider account and at the FreeLLMAPI router. Do
not put paid-provider keys in that gateway.

FreeLLMAPI's published aggregate token totals are estimates across changing
provider free tiers, not a guaranteed allowance for your accounts. Free helper
failure leaves the Claude-led task available and never triggers a paid model
fallback. This architecture does not try to exhaust quotas blindly.

## 5. Submit and inspect a task

```sh
curl -sS -X POST -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"kind":"backend","brief":"Propose an API for a task dashboard","developer":false,"use_free_helper":true}' \
  http://127.0.0.1:8792/hosted/tasks
```

Use the returned ID with `GET /hosted/tasks/{id}`. Other supported `kind`
values are `chat`, `research`, `frontend`, and `fullstack`.
You can cancel via `POST /hosted/tasks/{id}/cancel`. Failed or interrupted
provider-only tasks can be manually resumed by `POST .../resume`.

The current coordinator stores a Claude plan, OpenAI backend proposal and
Claude frontend proposal where applicable. Optional second opinions are
separate and are not always called. It preserves provider/model usage
metadata when supplied.

**No code execution has occurred.** Even a successful provider response
returns `verification.status=not_run`. APRIL's existing approval-based tool
execution and developer patch flow must be connected and independently
verified before the system can commit or deploy a proposed change.

## 6. Private ChatGPT MCP tool server

Install the optional MCP package via the `[hosted]` extra and start:

```sh
export APRIL_HOSTED_OWNER_TOKEN="$(cat ~/.config/april/hosted-owner.token)"
export APRIL_PLUGIN_ALLOW_TASK_START=1
python -m services.tri_triag.plugin_server
```

The MCP server is bound to `127.0.0.1:8793` and exposes
`start_task`, `get_status`, `get_result`, and `submit_review`.
A review note does **not** approve execution. Task creation from ChatGPT
is disabled unless `APRIL_PLUGIN_ALLOW_TASK_START=1`; review mutation is
separately controlled by `APRIL_PLUGIN_ALLOW_REVIEW=1`.

Use the MCP Inspector to verify initialization and the tools. To connect it
from ChatGPT Work, use a private secure MCP tunnel supported by your account,
or a separate properly authenticated HTTPS MCP deployment. **Do not port
forward the loopback service publicly** or assume a static shared bearer
token alone constitutes public plugin OAuth. OpenAI's public plugin
documentation requires appropriate MCP streamable HTTP, authentication
and authorization, and deployment requirements.

A ChatGPT plugin receives only the tool calls ChatGPT sends; it cannot read
arbitrary ChatGPT conversations, drive the ChatGPT browser UI, or extract
unlimited responses. Live Voice invocation availability must be tested in the
actual account after the plugin is installed.

## 7. What remains before merging to main

- Complete the migration from APRIL's existing Core/desktop/installer to this
  hosted-only runtime; the old `llama_cpp` defaults still exist in `main`.
- Integrate the new task ledger and Claude/OpenAI provider results with
  APRIL's existing unified memory, permissions, and authorized Tool Worker.
- Complete actual developer patch application, safe test execution, and
  two clean post-change verification passes.
- Validate sign-in and streaming with real eligible accounts without exposing
  credentials or triggering unintended charges.
- Verify the private MCP server through Inspector and ChatGPT Work, including
  authentication, disconnection, and read/write scopes.
- Run full repository CI, Mac installation tests and recovery checks.
- Obtain actual approval to publish, deploy or connect a private MCP server
  to ChatGPT on the user's behalf.

**This feature branch is a substantial executable preview, not a completed
migration or a production-ready deployment.**
