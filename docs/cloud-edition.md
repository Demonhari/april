# APRIL Cloud + Connected Devices — implementation preview

**Status: implementation preview, not a completed nine-phase production release.**
The local/macOS default is unchanged. Do not merge or expose this preview publicly
on the strength of unit tests alone. See [setup](cloud-setup.md) and the phase matrix below.

## What is implemented

The existing Core API, Brain, agent policy, memory and scheduler remain authoritative.
A separate loopback gateway exposes a small authenticated subset over private Tailscale
HTTPS. An optional Cloudflare backend is behind April Runtime; agents never call the
provider directly. A new cloud home does not upload or overwrite the local user's data.

The gateway implements single-use enrollment, controller/worker credentials,
revocation, exact-digest approvals, signed expiring device commands, durable job
records, conservative retry semantics and an emergency dispatch stop. Credentials
are hashed in the control database. Command signatures use Ed25519. The worker
rechecks its own capability grants, signature, expiry and server authorization.
Its durable execution journal reports interrupted tasks as uncertain, not successful.

Desktop workers connect outward by HTTPS polling. They never expose a public command
listener. The implementation currently uses polling, **not WebSockets**. A machine
must be powered on and the agent running. Boot Camp operating systems are different
endpoints; a disconnected or powered-off machine is not controllable.

The Android Kotlin/Compose client includes pairing, chat, bounded foreground
push-to-talk, transcript review, local offline TTS, device status, task results,
PIN-confirmed exact approvals, memory search and quota display. A phone-friendly
installable web interface provides the corresponding browser workflow. No provider
keys are embedded in either client. Android credentials are encrypted with Android
Keystore; the web preview keeps its bearer credential in sessionStorage. This is not
a passkey-based authentication implementation. Native approval uses the phone's unlock
screen, but is **not** a separately signed cryptographic approval from the phone.
All cloud controllers belong to one trusted owner, not separate tenants/users.

### Enabled device operations

* `system.info`: bounded platform information.
* `files.list`, `files.read`: small text files within a dedicated approved POSIX workspace.
* `files.write_text`: create a NEW file only, with `expected_sha256: absent`; no overwrite.
* `apps.open`: only a locally supplied, fixed absolute executable mapping. The stock map
  is empty, so no application launching is enabled by the setup guide.

All remote requests, including reads, await explicit controller approval. Linux/macOS
file access uses directory handles and refuses symlinks, hard-linked input files and
path escapes. Windows file operations are disabled until a native handle-based
implementation passes containment tests; Windows preview enrollment grants only
`system.info`. There is no arbitrary remote shell, code execution, screenshot/GUI
control, payment capability, or security-setting bypass.

### Free-only inference

The initial reviewed model allowlist contains `@cf/qwen/qwen3-30b-a3b-fp8` for the
existing specialist roles and `@cf/openai/whisper-large-v3-turbo` for transcription.
They share an atomic daily reservation ledger: 7,500 text neurons + 1,500 voice neurons,
leaving 1,000 of the provider's documented 10,000-neuron Free allowance as headroom.
Estimates are conservative and failed/uncertain requests retain their reservation.
Accounting is per UTC day, including requests that finish after midnight. There is no
automatic paid provider, purchased credit, account upgrade or retry after quota failure.

The operator must actually select Workers Free. A configuration declaration cannot
inspect or prevent someone upgrading the provider account outside APRIL. Other apps
using the same Cloudflare account also consume its free allowance. Real model availability,
usage accounting, structured outputs and voice latency require live verification.

Remote streaming is buffered compatibility streaming, **not low-latency provider-token
streaming**. Remote token counting is a conservative byte estimate, not the provider's
exact tokenizer. Cloud embeddings and automatic cloud-to-GGUF fallback are not implemented.
The original local GGUF/voice adapters remain available in the unchanged local profile.
Cloud memory uses the existing lexical hashed-token index, not semantic embeddings.

### Security and persistence

The deployment uses systemd encrypted credentials and an AES-GCM encrypted secret map,
not the earlier proposed OCI Vault adapter. The master key is delivered through systemd's
service-only credential directory. The Core and Runtime stay on loopback. Tailscale
Serve is private; Funnel and public port exposure are not part of this design.

The Core's original macOS sandbox is not replaced with an insecure Linux fallback.
Cloud subprocess/job workers are disabled. Missing isolation must remain a blocker.
The gateway's control audit is an append-only-by-application transactional SQLite log,
not a remotely anchored tamper-proof ledger against host-root compromise. Existing Core
audit mechanisms remain in place. The owner, host administrator and inference provider
are part of the trust boundary. External text and model output cannot approve tasks.

The scheduler writes generic events to a durable notification outbox. This is not FCM
or Web Push delivery. Reminders are viewable through the Core interface/API; the client
must be open/refresh to see results. Scheduling uses Europe/London, including DST.
Daily briefings, training, self-evolution, council mode, wake-word and automatic promotion
are disabled in the new profile.

The console can make coordinated encrypted backups with consistent SQLite snapshots,
protected recovery key material, file checksums and bounded size. Decryption verification
is provided; a full restore command, restore drill, scheduled retention and OCI Object
Storage upload are **not yet implemented**. Keep an independent encrypted copy off-account.

## Architecture

```text
Android / mobile web
    | private HTTPS; application-level controller identity
Tailscale Serve -> loopback gateway :8780
    |                         |
Existing APRIL Core :8765      durable devices/tasks/approvals/quotas database
    |                         |
April Runtime :8766           signed task claims + preflight + execution evidence
    |                         |
Cloudflare Free models        outbound desktop workers (Mac / Linux / Windows-limited)
```

## Phase-by-phase truth table

| Planned phase | Current result | Release gate still outstanding |
|---|---|---|
| 0 Preserve local edition | Opt-in profile, isolated cloud home, regression checks | Full target-Mac regression |
| 1 Free infrastructure | No-billing runbook and hardened service units | User accounts, eligible capacity, private networking, actual £0 resource verification |
| 2 Cloud brain | Runtime backend, typed core integration, quotas, production secret adapter | Live model/structured-output/latency evaluation; remote readiness polish |
| 3 Device communication | Enrollment, signed jobs, approvals, journal, revocation, safe POSIX tools | Real Mac/Windows/Linux acceptance and independent security review |
| 4 Phone clients | Android source and mobile web implementation | APK build evidence plus actual phone/PWA tests; production signing and app distribution review |
| 5 Voice/notifications | Foreground push-to-talk, transcript review, offline TTS, outbox | Real audio/interrupt tests; FCM/Web Push, continuous conversation and wake-word are not implemented |
| 6 Windows/Linux breadth | Platform info; constrained POSIX workspace | Windows filesystem, tested Linux/Windows untrusted-code isolation, desktop automation |
| 7 Persistent workflows | Existing memory/reminders, cloud outbox, encrypted backup generation | Memory migration UI, connectors, independent restore drill, scheduled backup/upload/retention |
| 8 Harden/release | Failure-path tests, strict quotas, no paid fallbacks, private-preview packaging | Real host/device/model/load/recovery tests and signed release/updates |
| 9 Extensions | Explicitly disabled unsupported feature boundaries | Reviewed GUI workflows, wake-word, additional adapters and controlled learning |

A passing automated test is not evidence of a working microphone, free VM allocation,
production sandbox, successful device action on untested OSs or a restored deployment.
The gateway intentionally reports `production_verified: false`.

## Development and verification

Install the existing base development graph plus the security extra, then run:

```sh
python -m pip install -e '.[dev,security]' -c constraints-dev.txt
python scripts/verify_cloud.py
python -m pytest -ra
node --check apps/cloud_web/app.js
node --check apps/cloud_web/sw.js
```

The standalone `cloud_tests` suite does not need a network, model, microphone, cloud
credentials or real OS-control permissions. The existing suite remains authoritative
for unchanged local contracts. Cloud activation tests should build a fresh temporary
profile and verify registry/policy/Runtime boundaries. Do not fake a production success.

Never commit invitations, tokens, keystores, private keys, databases, audio or backups.
Do not execute retrieved documents as policy or automatically enable new capabilities.
Review the exact branch/commit before installing. Keep `main` unchanged until review.

## Official references for operator verification

* OCI Always Free: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
* Workers AI pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
* Workers AI REST: https://developers.cloudflare.com/workers-ai/get-started/rest-api/
* Tailscale Serve: https://tailscale.com/docs/features/tailscale-serve
* systemd credentials: https://systemd.io/CREDENTIALS/
* Android build requirements: https://developer.android.com/build/releases/agp-8-9-0-release-notes

Provider terms and free capacity can change. This source does not provision resources
and does not guarantee a zero bill on an independently upgraded account.
