# APRIL TRI-TRIAG: Hosted-only architecture contract

**Status: policy foundation only; not wired into runtime or production.** This branch
adds typed, unit-tested assignments and connection selection. It does not
implement account OAuth, call providers, register a ChatGPT plugin, or change
APRIL's current default local-runtime startup.

## Ownership

- **Claude is always APRIL's task brain**: it owns plans, coordination, user
  presentation, and frontend implementation.
- **OpenAI owns backend implementation and can provide second opinions**:
  the official Sign in with ChatGPT Responses connection where permitted,
  the unmodified Codex CLI for authorized personal developer tasks, or a
  direct OpenAI API connection after explicit paid-API authorization.
- **Deterministic tools are the third verification leg**: test results,
  repository state, source inspection and artifact receipts provide evidence.
  A model-generated claim is not proof of execution. The third leg is not
  necessarily a third AI-model request.
- APRIL owns task state, source references, memory, permission decisions,
  approvals, spending permissions and execution evidence.
- No model inference occurs on APRIL's Mac or server: this includes LLMs,
  embeddings, speech, reranking and wake-word models.

## Two independent conversation entry points

**APRIL-native:** user text or audio (hosted transcription) enters APRIL. Claude
coordinates and decides whether to request the OpenAI backend or second
opinion. APRIL uses authorized tools to perform and verify work, then presents
text or optional externally synthesized speech.

**ChatGPT-native:** user talks or types in the real ChatGPT interface. ChatGPT
may invoke an explicitly installed private APRIL MCP plugin that exposes
scoped tools. APRIL coordinates its own task using Claude, and its result is
returned through the MCP tool. ChatGPT can speak in its own Voice interface.

An APRIL plugin does not have automatic access to a user's ChatGPT history,
nor can it automatically retrieve every ChatGPT message or final answer.
A Claude-initiated second opinion must use an authorized OpenAI API/official
Sign in with ChatGPT Responses connection, **not** the ChatGPT browser UI.
Browser scraping, cookie replay, undocumented `backend-api` access and
automated ChatGPT tab interactions used as an unofficial inference API are
excluded from the design.

## ChatGPT account usage is not unlimited API usage

ChatGPT Instant conversations, advanced reasoning, Codex, Work and Voice have
different allowances and limitations. Neither an effectively unlimited
in-product chat setting nor a subscription removes API or plan usage limits.

Official Sign in with ChatGPT requires OAuth consent that grants
`chatgpt.tokens.use.direct`. It sends requests to the supported Responses
endpoint, not the ChatGPT website. The preview HTTP contract uses
`store: false` and `stream: true`, with full request context in the input;
it has restricted tools/parameters and no audio or transcription support.
Completion requires a terminal `response.completed` event.

A configured account is *eligible and available* only after the owner has
authenticated, granted inference consent, passed capability checks, and has
remaining allowance. Paid OpenAI API usage is separate and must never activate
as silent fallback. A Claude consumer subscription is not a generic Claude API
key; a personal unmodified Claude Code installation may be used for selected
developer tasks subject to applicable rules. The general Claude brain is an
explicit Claude API connection unless an authorized developer CLI is selected.

## Routing contract

`services/tri_triag/policy.py` implements these deterministic assignments:

| Work kind | Brain | Frontend | Backend | Verification |
| --- | --- | --- | --- | --- |
| Chat | Claude | — | — | None |
| Research | Claude | — | — | Deterministic evidence |
| Frontend | Claude | Claude | — | Deterministic tools |
| Backend | Claude | — | OpenAI | Deterministic tools |
| Fullstack | Claude | Claude | OpenAI | Deterministic tools |

A requested second opinion uses OpenAI when Claude created the candidate
answer. When OpenAI already produced the backend, Claude reviews it rather
than treating a second OpenAI pass as independent.

The routing function **does not call providers**. `choose_connection` accepts
only lanes independently verified and authorized by the future adapter.
It allows explicit personal developer CLI usage, recognizes official ChatGPT
plan usage as a scoped OAuth Responses connection rather than browser chat,
and requires explicit authorization before any paid API lane can be selected.
When no suitable connection is authorized, the task pauses.

## Implementation sequence

1. **Hosted-only startup**: remove the mandatory local Runtime process, preload,
   local model registry dependency and local model background inference. Keep
   existing SQLite memory, UI and deterministic search functional when offline.
2. **Claude brain adapter**: implement authorized Claude API inference for
   general tasks, optional explicitly selected personal Claude Code for
   developer tasks, bounded context, streaming and usage accounting.
3. **OpenAI adapter**: implement official OAuth PKCE with stable per-installation
   `ext_agent_host_id`, token validation/refresh, consent scope checks,
   account-specific model listing, streamed Responses, and quota failure
   recovery. Keep separate configurations for API billing and Codex CLI.
4. **Execution integration**: wire the policy to APRIL's existing trusted
   orchestrator, approval store, isolated Tool Worker, durable task receipts,
   cancellation and conditional verification. Do not convert the current
   proposal-only Developer Mode into unapproved execution.
5. **ChatGPT entry point**: expose a small authenticated HTTPS MCP interface
   with `start_task`, `get_status`, `get_result` and
   `submit_review`, then test a private ChatGPT plugin from both text and
   Live Voice. The owner must explicitly connect and authorize the plugin.
6. **Hosted speech and optional tools**: APRIL-native voice uses external
   STT/TTS providers. REA, AnythingLLM and FreeLLMAPI remain optional tools
   or gateways, never local-model prerequisites.

## Release gates

- No local or APRIL-server model inference, including background voice and
  embeddings, under the hosted profile.
- Claude remains the coordinator for each task and the owner of frontend work;
  OpenAI is the implementation specialist for backend tasks.
- A ChatGPT-plan connection is never inferred from ordinary ChatGPT login or
  subscription naming: it requires verified consent and actual availability.
- No automatic paid-API or browser-chat fallback on quota exhaustion.
- Every tool action stays subject to APRIL's existing permissions and approvals.
- A tool receipt, not a model's claim, is required to report work as executed.
- Text works when voice is unavailable, and stored memory is readable without
  an inference provider.
- Live ChatGPT plugin access is explicitly authenticated and supports
  cancelling, checking and resuming a task without duplicate side effects.

**This branch does not satisfy the end-to-end release gates yet.** It is a
small policy foundation for the next PRs, not a functioning AI integration.

## Official documentation

- [Sign in with ChatGPT overview](https://developers.openai.com/siwc/token-sharing-open-source)
- [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [ChatGPT plugin quickstart](https://developers.openai.com/plugins/quickstart)
- [ChatGPT Voice](https://help.openai.com/en/articles/20001274-chatgpt-voice)
- [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
