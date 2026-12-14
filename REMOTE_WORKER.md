# Optional hosted read-only work

Use [private project sessions](docs/PRIVATE_PROJECT_SESSIONS.md) to review a one-time coding budget, start a Mac-approved check from your phone, inspect its output and continue a completed proposal.

See [linked conversations and adaptive jobs](docs/WORKER_UPGRADE.md) for automatic imports, conflict handling, event wakes and the opt-in extended limit of 96 attempts. Use the [Linux setup guide](docs/INFINITY_UPGRADE.md) for an existing private server.

APRIL includes a runnable, independently hosted worker for research and connected
app reads while your Mac is asleep. This repository does not deploy or subscribe
to a service. The worker runs only after you provision a server, credentials and
persistent storage and then connect it in APRIL's **Hosted read-only work** panel.

See [review and continuity](docs/REVIEW_AND_CONTINUITY.md) for optional EC2 provisioning, signed PR drafts, paired device conversations and workbook edits.

See [workspace delivery](docs/WORKSPACE_DELIVERY.md#keep-work-running-on-a-separate-machine) for the optional Linux setup wizard, SSH connection and reusable worker setups.

See [the desktop and worker guide](docs/DECEMBER_14_DESKTOP.md) to opt into scheduled checks of pinned GitHub paths, separate device credentials and the mobile jobs page. The server operator must configure these features. Leave both off to keep the original read-only behavior.

See [Hosted workflows](docs/HOSTED_WORKFLOWS.md) for one-time GitHub proposals
and finite watches. Reconnect after upgrading to discover these controls.
Draft-only proposal jobs use one plain text model request with selected GitHub source.
The ordinary read and recovery flow below applies to general tasks. For an
incomplete proposal, review a fresh task. For an interrupted watch, inspect
the original schedule and its remaining attempts. Neither special job accepts
a continuation, inbound email or event trigger.

## What it runs

The server uses the same bounded `chat_with_tools` inference path and fixed
read/computation dispatch as APRIL's local schedules. A submitted job contains a
title, prompt, authorized model, explicit provider list and web-search choice.
A job defaults to one segment and fifteen minutes. Worker 1.2 accepts optional,
explicitly reviewed limits of 1–12 segments and 1–120 total minutes. Output remains
bounded to 250,000 result characters across segments. Ordinary jobs have no
shell, coding runtime, desktop, browser, image billing, MCP extensions or provider
write tools. Only a separately enabled and reviewed source check can use a
restricted Codex runtime against a disposable copy. Provider access stays read-only. Returned documents/pages/messages remain untrusted evidence.

SQLite records queued, running, completed, paused, failed, interrupted and cancelled
jobs. A restart marks unfinished runs interrupted; it does not silently replay
them. Completed read receipts and bounded checkpoints are persisted during the
run, so they survive process interruption. Recurring schedules pause after
unfinished outcomes. Request IDs
deduplicate the same submission; uncertain client requests are not automatically
replayed. Remote results can be imported explicitly, or completed results can be
collected after a separate opt-in while APRIL is open. Imports are deduplicated
by owner, server and job ID. Incomplete remote output is stored as
incomplete local assistant history.

### Continue incomplete work

Upgrade and restart the worker from this version, then reconnect it in APRIL so
the desktop discovers recovery support. Legacy workers keep their original
submission format and do not receive new limit fields.

Choose **Review and continue** on an incomplete finished job. Native review
shows its original task, model, selected apps, web choice, saved checkpoint and
available receipt count. Confirmation submits a new job bound to that reviewed
snapshot. The server revalidates current scopes and rejects stale reviews or a
second continuation of the same parent. A continuation's uncertain network
response is recorded locally; refresh jobs to check the outcome rather than
automatically sending it again.

Saved observations are historical, untrusted evidence. Pending tool names are
planning hints; no raw call arguments are replayed. A continuation may perform
fresh reads under the original scope when needed. Original incomplete output
stays incomplete. Selected longer jobs continue only within the reviewed time
and segment limits and stop when they receive no new evidence. Credential
expiry, missing providers or server interruption still need operator review.

The recovery endpoints are authenticated `GET /v1/jobs/{id}/recovery` and
`POST /v1/jobs/{id}/resume` with exactly `digest` and `request_key`. The digest
binds the existing evidence and original specification; the client cannot change
model, providers or web permissions in that request. This is a bounded worker,
not a distributed queue or an automatically refreshed cloud identity service.

## Provision credentials explicitly

1. Open **Hosted read-only work** in APRIL and copy the displayed owner namespace.
   It is a SHA-256 identifier derived from your verified APRIL account; it is not
   your email or an authentication secret.
2. Copy `deploy/remote-worker/config.example.json` to a private file outside the
   repository. Give it mode `600` with `chmod 600 /your/private/worker-config.json`.
3. Generate a worker API key using a password manager or
   `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`. Use a distinct
   random URL-safe key for each owner namespace. Do not commit it.
4. Provision the server with a currently authorized **ChatGPT-plan access token**
   using your own documented, consented Sign in with ChatGPT authorization flow,
   and list the exact model identifiers that account is allowed to use.
   The sample contains placeholders, not working credentials. APRIL's Mac login,
   browser profile and provider Keychain entries are not copied to the worker.
   This worker does not implement a hosted OAuth registration/token-issuance
   service and does not accept `sk-` paid text API keys as a fallback.
5. Add only necessary read-only provider access tokens under `providers`, using
   names such as `github`, `render`, `gmail`, `drive`, `calendar`, `slack`, `notion`,
   `dropbox` or `microsoft`. Prefer provider tokens restricted to the required
   resources. Enable `allow_web` only if wanted and supported by your account.

Tokens can expire or be revoked. This service does not refresh manually supplied
ChatGPT-plan or provider tokens. Rotate the private configuration and restart the
single worker instance when necessary. A failed authorization produces a failed
receipt and pauses its schedule; no paid fallback is attempted. Successful text
sign-in on your Mac alone does not make the hosted worker ready.

### Credential health and renewal

Where the provider gives a known expiry, set `chatgpt_expires_at` to its Unix
timestamp and put provider timestamps in `provider_expires_at`, keyed by the
configured provider name. Omit a timestamp or use `null` if it is unknown.
These fields are operator-supplied lifecycle metadata; APRIL does not decode
unverified token claims or treat a future expiry as proof of live entitlement.

After connecting to worker 1.2, choose **Check service** in **Worker health and
task inbox**. It shows unknown, valid-within-configured-lifetime, expiring-within-
one-hour, or expired state for the plan and each provider, plus queue counts.
The authenticated `/v1/health` endpoint contains no credentials. This explicit
read does not call the provider or incur model usage. Reconnect an older saved
connection once to discover the new health and inbox controls.

Known expired credentials block new manual/scheduled submissions and are checked
again before queued inference and whenever a token is used. An expired unselected
provider does not block unrelated jobs. Scheduled submission failures pause the
schedule. Accepted email deliveries retain a durable failed-job receipt instead
of disappearing if authorization expired. Rotate through the provider's supported
server authorization flow, update the private configuration, and restart the
single worker. Review incomplete work before continuing it; credential renewal
does not replay any run. A token with unknown expiry may still be revoked or
expire at the provider and produce the ordinary failed receipt.

## Run the service

Use Python 3.11–3.13 and install this repository's requirements in a dedicated
server environment. For a local server process behind your HTTPS reverse proxy:

```bash
python3 -m venv .worker-venv
.worker-venv/bin/python -m pip install -r requirements.txt
APRIL_REMOTE_CONFIG=/your/private/worker-config.json \
APRIL_REMOTE_DB=/your/private/worker-data/jobs.sqlite3 \
.worker-venv/bin/python remote_worker.py --host 127.0.0.1 --port 8769
```

Terminate TLS at your reverse proxy and expose a public HTTPS origin on port 443.
The APRIL client accepts HTTPS origins only, rejects credentials/query strings in
URLs, performs a public-address DNS preflight, and does not follow redirects.
The preflight is not an IP-pinned network sandbox; operate a trusted endpoint.
Place request/connection rate limits at the reverse proxy as well. The service
does not configure DNS, certificates, a firewall or an account for you.

The alternative `APRIL_REMOTE_CONFIG_JSON` environment variable supports hosts
with a secret environment-variable facility. Never put its value in a build
argument, committed YAML or command history. The Dockerfile copies explicit
source files and does not copy the whole local checkout or your APRIL profile.

`deploy/remote-worker/render.yaml` is an optional **review-before-deployment**
Render blueprint with one process and a persistent disk. It describes a paid
hosting plan; review the provider's current pricing before creating it. Set
`APRIL_REMOTE_CONFIG_JSON` through the host's secret settings. No service has been
created or credentials configured by adding this template. Keep one worker
instance per SQLite database; this version does not provide distributed locking
or horizontally scaled scheduling.

Protect the server's credential file and job database, restrict administrator
access and keep encrypted backups using your hosting platform. The SQLite job
database contains submitted prompts, provider evidence and generated results;
this worker does not claim client-side encryption of those remote records.

## Connect and run from APRIL

Enter the worker HTTPS origin, then enter its API key in APRIL's native secure
field. The connection verifies the owner namespace and available read-only
scopes. The key is account scoped in macOS Keychain and never supplied to the
model or WebView.

Choose a server-authorized model, write the task and explicitly select its read
providers/web permission. **Review and submit one job** shows the exact JSON in
a native confirmation before uploading it. A recurring schedule additionally
reviews its first-run time and interval (minimum five minutes). Jobs continue on
the server when the Mac sleeps or APRIL closes, subject to server availability,
token validity and plan allowance. Use **Refresh** to see receipts, cancel jobs,
pause schedules, remove completed remote records and import results into chat.
Choose **Enable automatic import** to collect finished jobs without
refreshing the panel. Choose an interval from one minute to one hour; **Check
now** starts a bounded pass immediately. Each pass reads the latest one hundred
jobs and imports at most five completed results within forty-five seconds.
Previously imported jobs are skipped. Transient errors back off; authorization
failures pause collection. Pausing, reconnecting or signing out invalidates any
in-flight import before its database commit. This setting never submits jobs,
retries execution or uploads native credentials, and it works only while APRIL
is running. Older unimported jobs remain available through manual import.
Disconnecting removes the local API key; it does not cancel already authorized
server work. There is no push-notification service in this release.

## Authenticated event triggers

Operators can add a fixed trigger to the private server configuration:

```json
{
  "id": "deployment-check",
  "token": "A_SEPARATE_RANDOM_URLSAFE_SECRET_AT_LEAST_32_CHARACTERS",
  "owner_namespace": "THE_SAME_64_CHARACTER_OWNER_NAMESPACE",
  "job": {
    "title": "Read deployment status",
    "prompt": "Read the configured service's deployment state and report errors with evidence.",
    "model": "AN_AUTHORIZED_MODEL_IDENTIFIER",
    "providers": ["render"],
    "web": false
  }
}
```

Put this object inside the configuration's `triggers` array. An external system
that you authorize can POST `{"event_id":"a-unique-event-identifier"}` to
`/v1/events/deployment-check` with `Authorization: Bearer <trigger token>`.
The endpoint accepts no replacement prompt, model, provider scopes, URLs or
commands. Repeating an event ID returns its existing job; new events are limited
to one per trigger every five minutes. Trigger keys do not permit listing other
jobs. Provision and rotate them separately from each user's worker API key.

Event delivery identifiers survive result removal and restarts, so deleting a
job cannot silently make an old event run again. Each account retains at most
10,000 event identifiers; operator review is required at that bound. The event
receipt and job are committed together.

## Signed GitHub and Slack events

Use a dedicated entry in `triggers` with the same `id`, `owner_namespace` and
fixed `job` fields shown above. Add exactly one `source` object from the examples
below. For these entries `token` holds the provider signing secret. Bearer
delivery to `/v1/events` is disabled for signed entries.

```json
{"provider":"github","repository":"owner/project","event":"pull_request"}
```

Choose the repository name exactly as GitHub reports it. Choose one of
`pull_request`, `issues` or `push`. Register a JSON webhook at
`https://YOUR_WORKER/v1/hooks/TRIGGER_ID` with its own random URL-safe secret
of 32–256 characters. Include the same secret in the private trigger entry.
A verified ping does not queue a job. The worker checks the SHA-256 signature
and repository, filters branch pushes or selected issue/PR actions, and deduplicates
the signed body. Enable only the selected event on that webhook.

For a revision-specific review, set `"review": true` on a GitHub `pull_request`
source and select only GitHub in the job, with web disabled. This mode deduplicates
by repository, PR and head commit. See [reviewing pull requests](docs/REVIEW_AND_CONTINUITY.md#review-pull-requests)
for revision checks, rate limits and the separate local approval to post.

```json
{"provider":"slack","team":"T123456","channel":"C123456","app":"A123456"}
```

Use the Slack app signing secret for this dedicated trigger. Set the Events
API Request URL to the matching HTTPS hook path and subscribe to the appropriate
channel message event. The worker answers signed verification challenges,
checks the signature and timestamp within five minutes, and requires the exact
workspace, app and channel. Bot and subtype messages are ignored. The Slack
event ID supplies deduplication. Each trigger secret must be unique.

Forward the raw body and original signature headers through your HTTPS proxy.
Payloads above 512 KiB are rejected. The endpoint acknowledges valid deliveries
without returning job contents. Only a receipt identifier derived from the
event is queued alongside a fixed task. Use the existing explicitly configured
read permissions to look up current project information. Event text is excluded
from the prompt. The same five-minute rate limit and durable idempotency rules
apply. Rate-limited events receive HTTP 429 and are not buffered.

## Inbound email tasks

Worker 1.2 includes an opt-in **SES/SNS inbox** with actual provider-signature
verification and fixed server-configured read-only task scopes. Exact sender
and envelope recipient allowlists, SES spam/virus/DMARC checks, bounded MIME
handling, durable delivery receipts and replay protection apply before work is
accepted. The inbox worker never sends mail or supplies execution tools. A [separate owner-only sender](deploy/remote-worker/EMAIL_SETUP.md#optional-owner-only-replies) can deliver completed results when explicitly configured. Text/CSV/JSON
attachments can contribute bounded source text; unsupported attachment content
is explicitly omitted and represented by size/type/hash metadata.

See [EMAIL_SETUP.md](deploy/remote-worker/EMAIL_SETUP.md) for the executable setup
flow, private configuration example, explicit subscription confirmation command,
provider requirements, retention and content limits. No mailbox or AWS resource
is created automatically. The native **Check service** action lists only the
current account's configured routes and verified receipts; email results use
the same cancellation, incomplete-work review and explicit/opted-in import
workflow as other remote jobs.

## Verification scope

Offline tests exercise real SQLite durability, namespace isolation, fixed
read-only dispatch, scheduling, idempotency, authenticated triggers, cancellation,
failure handling, API boundaries and local result import with controlled fake
inference. Inbound tests use real generated RSA signatures and local certificate
fixtures, cover signature tampering and certificate-URL restrictions, exercise
MIME bounds, concurrent redelivery and crash-safe receipt transactions, and never
send mail or call AWS. Credential tests cover expiry before/during inference and
schedule pause. A production setup still needs real authorization, permitted models,
provider scopes, TLS, persistent disk and a live run. No live hosting, OAuth
registration, paid deployment, always-valid token service, public sharing,
multi-user live editing or cross-device push delivery is claimed.
