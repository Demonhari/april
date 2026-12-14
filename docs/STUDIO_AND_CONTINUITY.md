# GitHub studio, work history and devices

For updated controls and limits, see [Extended work on Mac](EXTENDED_WORKFLOWS.md). Rebuild the Mac app to install the controls. Existing accounts keep their current chat, permissions and local storage. No hosted worker, SSH mount, recording, team account or web service starts on launch.

## Preview the latest GitHub revision

1. Connect GitHub with read permission for the project. Set up the isolated Docker preview environment in APRIL. Open an ordinary saved chat and choose **GitHub studio**.
2. Check the repository, branch and optional subdirectory. APRIL can suggest the repository from a GitHub URL in the draft or the last user message. The default branch field is `main`.
3. For a ready-made site, choose **Static index.html**. For a JavaScript build, enable **Local work** with the restricted Codex runtime and a compatible Node toolchain. Select the correct output directory for `npm run build`.
4. Choose **Preview latest commit**. Review the archive read and any separate build request. Compare the displayed commit and omitted-file count with the source you intended. APRIL verifies the Git blob hashes and checks the branch again after download. Your local checkout stays untouched.
5. Click the rendered page to interact. **Comment on a point** adds a reviewed screenshot copy and coordinates to a draft. **Record demo** captures up to 30 preview frames, then saves a GIF to your chosen destination.

Only pixels reach the chat window. The preview inlines supported assets and resolves literal local JavaScript module imports inside the offline sandbox. External APIs, server rendering, arbitrary routes, computed imports and remote fonts can be unavailable. Missing resources can affect appearance. Use a single-page build with bundled assets. A changed input or an unconfirmed build blocks rendering of build output.

## Review pull requests

Open a repository, **Requested from me**, or **Authored by me** in GitHub studio. The inbox shows up to 50 open requests. Inspect related base and head branches, checks and changed lines. Static checks highlight potential merge markers, focused tests and whitespace issues. A line comment requires a separate reviewed GitHub action. A moved head invalidates that action. The provider can still change between the check and publication.

**Review diff with APRIL** starts a chat review of up to 80,000 characters from the first 50 changed files. **Review new revisions** includes the initial review and checks for new heads every five minutes for one hour. It starts up to four reviews using your plan. Only one such watch is active per app session. **Stop reviews**, signing out or quitting ends it. Closing the panel leaves it active. Review results stay in chat. Branch relationships do not automatically rebase, reorder or merge pull requests.

## Project jobs and continuing a proposal

Upgrade the separately provisioned worker and reconnect it. The worker needs its own plan authorization, read-only GitHub access, the approved restricted runtime, a toolchain and `allow_isolated_checks` enabled for the account. The stock service image alone does not supply every build toolchain. The Mac never forwards its sign-in credentials.

In **Hosted read-only work**, select a model and isolated check. Enter the repository, branch and full starting commit. Under **Project workspace**, select the full project and optional root directory. Leave the path list empty unless you want to allow additional new text files. Enter those paths relative to the selected root. APRIL verifies absence against the source tree, including excluded entries.

- Up to 4,000 eligible files, 64 MB in total, with an 8 MB individual limit. The whole archive must be downloadable. Symlinks, suspicious credentials, sensitive paths, generated dependency directories and unsupported entries are excluded. Review the repository yourself before granting access.
- Dependency staging supports up to 650 public registry entries in npm lockfile versions 2 and 3 with SHA-512 integrity. Registry authentication, package installation scripts and arbitrary network access inside commands are unavailable. Packages requiring postinstall, native toolchains or private registries may fail. Repository build commands can still execute code inside the approved sandbox.
- To continue, enter a completed project job ID on the same worker account with the same repository, branch, commit, root and output paths. APRIL reconstructs its proposed files and returns the cumulative change. It does not preserve live processes, dependency state or untracked build products.
- A one-time check can use up to two restricted turns. Scheduled project jobs can run up to 32 times, at least 15 minutes apart. **Follow new branch commits** includes future code and requires a schedule. Each attempt starts fresh. A proposal or unconfirmed check pauses the schedule. Selected-file schedules retain their eight-run limit. On the Mac, **Scheduled builds** can repeat an approved local snapshot up to 32 times.
- Import a proposal, inspect actual changes, then choose whether to publish through the existing review-branch workflow. A zero exit reflects the observed command and selected source hashes. It does not establish comprehensive test coverage or prove deployment.

## Follow-ups, recording and meetings

In **Responsibilities**, link work or schedules and enable automatic preparation. Review a limit of 1–20 automatic runs. Each approval covers that objective revision and model for the current app session. Up to two independent follow-ups may begin together, subject to task capacity. Each gets three segments or 15 minutes. Checks can move closer to linked scheduled or running work. Completed follow-ups alone never trigger another run. A failed or unresolved item needs attention.

By default **Work history** records the app names you select, coarse types of completed APRIL desktop actions and notes you add. It samples foreground app changes every five seconds while the original saved conversation remains active. A lost heartbeat, a chat change or eight hours ends collection. The local account retains up to 1,000 entries. **Clear history** removes these entries and stops recording. No window contents, typing or control values are captured. Review repeated steps, edit the demonstration and save a skill or draft a replay. Replays use fresh app grants and action reviews. Saved skills survive history clearing.

A selected meeting app appearing in front can prompt a reminder. An active input device can suggest a call, but cannot identify the source. In **Voice**, read Google Calendar or Outlook with a separate approval to select an event. Verify participant consent before recording. The default limits are one hour for meetings and two minutes for visuals. The extended option allows up to four hours or 360,000 transcript characters for meetings, and up to ten minutes or 60 visual frames for a linked billed voice session. Keep Voice open. Closing or hiding the app stops capture. For long transcripts, **Save page in Space** splits the text into pages. **Summarize and draft actions** sends the reviewed transcript, focus and notes to the chosen model. A large request can exceed the model's available context. Actions remain drafts.

## Paired device

In **Hosted read-only work**, choose **Pair with this Mac**. Set a chat-turn allowance of 0–20. Zero gives read access to messages. Any separate coding approval still requires staging on the Mac. By default the current ordinary saved chat is included. You may also include the currently listed ordinary chats, up to 1,000. Private and temporary stores remain separate. Save the session code privately before closing the Mac confirmation.

Use your own authenticated SSH client to forward the displayed port from the other device to the Mac loopback address. With example port 51234 and an already trusted SSH alias, run the following on the other device.

```sh
ssh -N -T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -L 127.0.0.1:51234:127.0.0.1:51234 my-mac
```

On a phone use the equivalent local forwarding option. Open [the loopback page](http://127.0.0.1:51234) using the actual port, enter the code and connect. Do not publicly proxy the port. The Mac serves the selected chat text directly. No separate copy of attachments or account history is synchronized to a cloud account. Keep the Mac awake. The code expires after the selected 1, 4, 12 or 24 hours, sign-out, app exit, replacement or **Stop pairing**. Disconnecting the page clears its local display. To revoke the session use **Stop pairing** on the Mac.

For coding approval choose **Review one run with paired device** in **Scheduled builds**. The Mac first reviews the exact task, path and source digest. The paired device can approve or decline once. Changed grants or source block execution. **Stop schedule** cancels a pending request. Review build outcomes on the Mac. Phone access to separately hosted read-only jobs remains independent.

## SSH development folder

With macFUSE and SSHFS installed separately, a trusted SSH host alias, a known host key and your own empty local directory, use Terminal from the source checkout.

```sh
python3 scripts/april_workspace.py dev /srv/project "$HOME/AprilRemote"
```

Keep the command open and select the mounted folder in APRIL. The helper uses a foreground reconnecting SSHFS mount with host verification. The default is read-only. To make owner-reviewed remote file edits possible, add `--write` and confirm in Terminal. Eject the mount in Finder when done. Commands execute on the Mac or configured isolated worker. This helper does not install a remote agent or run a shell on the server. Some remote filesystems lack permissions and metadata needed for safe edits. APRIL can decline those workspaces.

## Team documents and AI editing

Upgrade the independently hosted HTTPS sharing service using its existing Docker build. Keep its publishing key and database setup. Add `APRIL_TEAM_ACCOUNTS` as JSON mapping each named account to a distinct SHA-256 digest and project roles. Generate a separate 43-character code and its digest per account in a private terminal on your host.

```sh
python3 -c 'import secrets,hashlib; code=secrets.token_urlsafe(32); print(code,hashlib.sha256(code.encode()).hexdigest())'
```

```json
{
  "alex": {"sha256": "<64 lowercase hex characters>", "projects": {"launch": "owner"}},
  "sam": {"sha256": "<different digest>", "projects": {"launch": "commenter"}}
}
```

Restart after membership changes. The operator manages membership. Owners and editors can save files and reviewed AI revisions. Commenters can also discuss and request edits. Viewers read. All versions and messages remain on that host until the operator removes them. Back up its database and control retention. The web client signs in with the account code at the root URL. Open or create a text document, discuss it and inspect earlier revisions.

In APRIL, open **Project sharing → Team projects**. Enter the project and document names. At the native prompt provide the HTTPS origin followed by `/#` and your account code. Read the document and discussion, then choose whether to draft with APRIL. Review the latest complete answer and edit it before publication. A new server version blocks saving. Refresh before resolving conflicts or uncertain outcomes. The service never receives your Mac model credentials. Sharing a team document with the model requires permission to share that material.

## Website hosting and analysis

For a reviewed website handoff, enter a domain under **Include an independent HTTPS host**. The optional application backend adds a member page at `/_april/`, a same-origin API, SQLite records and uploads, daily page request counts, and a configurable release directory. The generated HOSTING.md explains setup, member codes, limits and rollback. Static hosting remains the default. Use only trusted site scripts on a dedicated origin. The private Compose service requires your own host, DNS, member setup and backups. Saving the ZIP creates no service or charges.

For **Data analysis**, column summaries include inclusive quartiles, population standard deviation and outlier counts. **One-time Python analysis with Local work** uses an approved restricted Codex runtime and up to three disposable JSON table copies of 8 MB each. It shows generated code and the reported result after an observed successful command with unchanged tables. Review the code before relying on the conclusion. Stateful notebooks still require the isolated Docker environment.

The composer accepts supported drops or pastes up to ten files and 32 MiB per batch, subject to pending attachment limits. Batch files use the ordinary file import policy and can retain metadata. The single still-image workflow re-encodes PNG, JPEG and WebP. Skill matching accepts alternative whole phrases separated by a vertical bar. Editing a skill invalidates its automatic match. New project conventions and personal work statements are saved as suggestions for review.
