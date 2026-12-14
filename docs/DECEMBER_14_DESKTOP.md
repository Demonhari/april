# Desktop and hosted workflows, 14 December

See the [GitHub studio and continuity guide](STUDIO_AND_CONTINUITY.md) for newer hosting, device, review, attachment, capture and follow-up options.

Rebuild APRIL from this checkout to get the new desktop controls. Existing accounts can keep using ordinary chat. No server, site, device key, capture session or schedule is created on launch. Each optional service has separate setup. The packaged version number is unchanged.

## Everyday use

| Where | What to do | Scope |
| --- | --- | --- |
| Chat history | Use the star to pin a chat. Sort by recent update, oldest update or title. | Pins stay with the local account. Sorting applies within the displayed history. |
| Message box | Paste or drop one still PNG, JPEG or WebP, then confirm the local copy. | Up to 12 MiB and 20 megapixels. APRIL re-encodes the pixels as PNG and strips metadata. Removing an attachment leaves its Library copy. Only submitting sends it. |
| Turn options | Open **Manage matching phrases**, save a phrase against a skill and enable matching for this session. | Matches whole words, ignoring case and punctuation, on ordinary submitted text. Explicit skills take priority. Editing the skill invalidates the approval. |
| Connected tools | Type a connected extension's name, then select its suggestion for this message. | A suggestion grants no permission. Private data, extension calls and external actions keep their existing reviews. |
| Memory | Enable suggestions in a project and try “Our project deadline is Friday.” Review the source before accepting it. | APRIL also detects goals, names, technology choices, coding standards and target platforms. Suggestions stay in that project. |
| Automatic preferences | With explicit preference saving enabled, try “I prefer dates in DD/MM/YYYY format.” | Standalone comparison, example language and time formatting preferences are supported. Conflicts, quoted instructions and project facts still need review. |
| Analytics | Select open datasets and request column summaries. | Local counts, missing values, ranges, mean, median and outliers require no Docker engine. Outliers use 1.5 times the interquartile range and inclusive quartiles. |
| Python analysis | With Docker running, approve the image build in Analytics. | The build downloads packages, copies only bundled build inputs and probes isolation. Starting sessions and running code retain separate reviews. |

## Follow-up work

In **Responsibilities**, link saved work or a schedule. Enable automatic preparation and choose a run limit and **Approve follow-up runs** with the desired model. APRIL requests native confirmation for that revision. When the next eligible evidence change creates a new work item, APRIL consumes one run from the grant before starting a new Work chat. The limit is three segments or 15 minutes. It uses plan allowance and ordinary conversation context. No pending composer materials, private apps or external actions are selected.

The Mac must be awake and APRIL must be signed in and running. You can cancel the grant before it fires. An unresolved earlier action blocks another automatic preparation. A changed objective, sign-out or restart requires a new grant. Review progress in Work items. A failed or interrupted task needs manual attention.

## Review a build without changing the checkout

Choose the same Git project for **Coding workspace** and **Local work**, then open **Scheduled builds**. Select a command, enter the task and choose a delay, interval and count. Zero delay starts the first check immediately. One authorization covers 1–32 runs, spaced 15 minutes to 24 hours apart. Read the scope and digest in the native dialog. The snapshot can include uncommitted work and nonignored new files.

APRIL rechecks the Git snapshot before each run. It creates a disposable directory and requests the chosen command using the official restricted Codex runtime. A run has up to two turns including one repair attempt and a 15-minute deadline. Commands cannot request expanded access or use the network. Supply a runtime with required toolchains already installed. Ignored dependency directories, private paths, generated outputs and the Git database are outside the copy. A project that needs them can fail.

**Refresh results** shows account-local receipts and proposed text patches. A zero exit requires matched command start and completion events from the copy root and matching selected file hashes. This records what the runtime reported for those inputs. It cannot establish test coverage or certify the full repository. APRIL returns changes to selected paths only. Inspect the patch and rerun checks in your full project before publication. A patch, source change, missing confirmation or error ends the local series. **Stop schedule** cancels active work. Closing APRIL removes the grant and outstanding runs do not replay.

## Hosted checks and phone access

Follow the [worker instructions](../REMOTE_WORKER.md) first. Use a dedicated trusted HTTPS origin and independent server credentials. Update the worker and reconnect APRIL to refresh capabilities. The standard worker image has neither a bundled Codex CLI nor your Mac's account or project files.

### Run selected GitHub checks

1. Provision a compatible official Codex CLI and the necessary toolchains on a dedicated worker that supports the restricted sandbox. Check that the worker user can find the executable. Keep the account's GitHub credential read-only. Set `"allow_isolated_checks": true` only for accounts approved for this runtime. A disabled or incompatible runtime cannot provide test evidence.
2. In **Hosted read-only work**, enter a title, task and model. Open **Draft GitHub changes on the worker**. Review the repository, branch, exact commit and paths. Leave **Draft only** selected for a single text proposal. To run a check choose a command. Include the project settings and tests the command needs. The limit for isolated checks is 100 selected paths and 3 MB of eligible source, with individual file and returned patch limits.
3. For an immediate check choose **Review source task**. For a delayed or repeating check set the first run and interval in **Recurring schedule**, then use **Review scheduled checks** in the source section. Approve 1–8 independent attempts at least 15 minutes apart. The same commit and selected files apply to every run. The Mac can sleep after submission.
4. A moved branch or failed job pauses the schedule. A proposal, unconfirmed check or exhausted run count ends it. Review the result and evidence on the Mac before starting another schedule. Importing a result cannot apply edits. Publishing uses the existing separate, native GitHub review. The worker has no GitHub write path.

### Continue from another device

On a trusted private terminal generate a random device key and its digest. Do not reuse the worker API key or another service credential.

```sh
python3 - <<'PY'
import hashlib
import secrets
key = secrets.token_urlsafe(32)
print("Device key", key)
print("Worker digest", hashlib.sha256(key.encode()).hexdigest())
PY
```

Store the key privately. Add only the digest as the account's `device_key_sha256` field in the worker's private configuration. Restart the service and reconnect APRIL. Remove or rotate that field and restart the worker to revoke access. Do not log authorization headers.

Open `/phone/` on that HTTPS origin and enter the separate key. Any holder can see that account's hosted job titles and results, including results from previously authorized providers, cancel jobs and spend plan allowance on text requests. New phone requests use no connected apps or web access. The device has no schedule administration, local Mac access or publishing controls. The page keeps its key in memory until disconnect or reload.

In the Mac's remote work panel **Use last chat exchange** copies text from a completed ordinary exchange into an unsent job draft. Inspect the excerpt, remove sensitive details, add your next request and approve submission. The phone page can continue from a completed result. The Mac can import completed jobs. This handoff excludes local attachments, private chats, open windows and the rest of local history.

## Voice, meeting notes and visual sharing

Use a saved conversation on macOS 15 or later. Select an installed speech language in Voice. Get permission from participants before capturing meeting audio.

- Choose **Meeting** and approve microphone, speech and system audio access. The Mac transcribes two channels locally for up to an hour. Channel labels distinguish microphone and system audio. They do not identify individual speakers. Other audible apps can be included. Raw audio is discarded. Check partial phrases and correct the text before saving a Space page or preparing a summary request. The request remains unsent until you submit it.
- For **Share main screen** or **Share camera**, start a linked real-time voice session, enter a question, then review the source. The entire main display or the default camera can contain private details. The separately billed voice session receives up to 12 sampled frames over two minutes, at least ten seconds apart while listening. Each frame can prompt a response. This is sampled input, without a continuous video feed.
- Choose **Stop capture**, close Voice or switch conversations to end capture. Loss of the control heartbeat expires the session after eight seconds. Save meeting text before switching conversations. Mac permissions, installed languages, audio routing and device behavior need validation on the target machine.

## Share a revision or serve a static site

The [sharing host](../deploy/sharing/README.md) supports separately revocable links and comments tied to revisions. In Space select a saved item without embedded assets. Loading a hosted copy validates it and opens an unsaved draft. Publishing requires native review of the host, revision and replacement. A concurrent save requires a new read and review. Links are entered in a native secure field for one exchange. Browser participants can enable live editing of the shared copy. Local originals stay separate.

In the website release panel enter an optional DNS name and choose restricted or public access before saving the ZIP. The archive adds `Caddyfile`, `compose.yaml` and `HOSTING.md`. Restricted access requires a bcrypt hash before startup. Only the captured static directory is mounted for serving. Inspect the domain, site and files, then follow the archive instructions on your own Docker host. Saving a ZIP does not reserve a domain, purchase hosting or publish content. The existing Render deployment flow remains separate.

## Acceptance checks

The offline tests exercise permissions, cancellation, stale or missing command evidence, version conflicts, scheduled checks, hosted jobs, the browser interface and static exports. The worker tests use local fixtures. For live acceptance, use a harmless sample repository, a non-sensitive meeting with consent and a test domain. Verify the sign-in, isolated runtime, camera, microphone, on-device language pack, HTTPS access control and deployment on the machines you intend to use.
