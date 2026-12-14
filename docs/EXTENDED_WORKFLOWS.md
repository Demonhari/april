# Extended work on Mac

Rebuild APRIL to install the desktop changes. Existing accounts can keep using ordinary chat without connecting another service. This guide covers the additional options in Studio, Running tasks, Responsibilities and Project sharing. It supersedes earlier limits for these controls.

See [workspace delivery](WORKSPACE_DELIVERY.md) for the newest controls, browser examples and server setup.

## Live preview beside chat

Set up the existing isolated preview image. Open a saved conversation and **GitHub studio**. Choose a repository revision or **Watch local build**.

* **Local output** requires a coding workspace and a static output directory inside it. Select that directory in the native picker. While the panel is visible, APRIL checks for changes roughly every five seconds for up to 15 minutes and restarts the protected preview when the digest changes. Use an output folder of at most 12 MB. Demo recording pauses refresh. A directory replacement or an inconsistent read can require a fresh selection. Rebuild the site yourself or use the approved coding workflow.
* **Repository previews** resolve literal relative and root-relative JS and MJS imports, re-exports and dynamic imports with literals or simple constants. Complex computed imports, external CDNs, server-rendering frameworks and bare package names can require a build. The graph is limited to 500 scripts, 100 levels and the existing 6 MB asset budget. The missing resource count is an estimate.
* **Optional project API** reads one file named `april_api.py` at the selected GitHub project root. Review the commit and enable the separate container. It runs a single Python standard-library handler with no network or project filesystem mounts, for up to 15 minutes or 100 calls. The path must start with `/api/`. The site may issue GET, POST, PUT, PATCH or DELETE with at most 8 KiB of JSON. Return JSON-serializable data within 64 KiB in three seconds. Preview state is temporary by default. Opt in to save the supplied `preview_state` dictionary for this chat and revision. An optional `render()` supplies startup HTML.

Example handler for an in-memory counter

```python
count = 0

def handle(method, path, body):
    global count
    if path != "/api/counter":
        return {"error": "Unknown route"}
    if method == "POST":
        count += 1
    return {"count": count}
```

From a page script, send a POST to `/api/counter` and read the response as JSON. The browser handles only the local routes. No service is listening on a host port. The deployed site needs its own backend.

## Code review, hosted checks and SSH

* Use **Team requests** with the GitHub organization and team slug. Pins stay in this APRIL account. A viewed file is tied to one request and head SHA. **Watch repository** checks the first 50 open pull requests every five minutes for one hour, including an initial check. Up to four non-draft revisions can start review chats. Stop the watch in Studio. The watch consumes plan allowance. It never posts reviews.
* Enter a namespace and project in the repository field for **GitLab requests**. Supply a read_api token in the native prompt for each read. The first 50 open merge requests and up to 50 file diffs are supported. Set `APRIL_GITLAB_ORIGIN` to use a self-managed instance. Watching an open request and posting a reviewed note are separate actions.
* In **Hosted read-only work**, configure a server with project checks. Enter the pinned revision, folder, check and eligible additions. **Save setup** stores the recipe on this Mac by default. Choose **Connected worker** to make it available to the same account on other Macs. **List** and **Load** restore it. Loading can check the most recently submitted matching job. Confirm the previous ID before launching. A completed job can contain an unsuccessful check, so inspect the receipt. A clean copy is used each time. Verified public npm archives can be cached. Credentials, arbitrary startup commands and running processes are excluded.
* For SSH transport, run an independently provisioned APRIL worker bound to 127.0.0.1 on port 8769 on the remote machine. Configure its plan, repositories and isolated checks there. Verify the machine's SSH host key independently and set up key authentication on your Mac. Enter `ssh://user@hostname` as the worker origin, then review the connection and enter the worker API key in the secure prompt. APRIL uses the system SSH client on port 22 with strict host checking, no agent forwarding and a single stdio forward to the loopback worker. The client skips SSH configuration files and shell commands. The worker enforces the same read-only job policy as HTTPS. You can still mount a separate project via SSHFS.

## Longer tasks and proactive reviews

* **Running tasks → Run parallel chats** can draft two or three separate requests from one goal. Review the prompts and start the group explicitly. Each uses its own saved chat.
* For local Work, Code and Research, review up to 96 continuation segments over 24 hours. These are upper bounds. Existing pause conditions and approvals remain in effect. Local work requires an awake Mac with APRIL open.
* **Responsibilities** offers timed check-ins alongside evidence-triggered follow-ups. Choose 15 minutes, one hour, four hours or a day, and approve 1–20 checks. A check uses the then-current linked evidence, including when it has not changed. It runs in a saved chat with no composer attachments, private connector selection or execution. Missed intervals are combined. Sign-out, exit and objective revisions end permission.
* **Persistent reasoning** uses the [Astra persistent reasoning beta](https://developers.openai.com/api/docs/guides/persistent-reasoning) and [background responses](https://developers.openai.com/api/docs/guides/background). It requires separate OpenAI API access, model eligibility and billing. Open **Running tasks**, load tasks and connect a dedicated key in the native prompt. Review the exact text and output-token ceiling including reasoning, then confirm. Only the supplied prompt goes to this request. It can run at the provider for up to 24 hours and incur substantial charges. Use **Check status** or opt in to refresh one task per minute while the panel is open. Only completed answers appear. Use **Cancel task** before deleting the chat, disconnecting the key or changing API projects. Closing the window does not cancel provider work. A lost submission acknowledgement is recorded as uncertain. Check usage with the provider before submitting again.
* The optional voice, image and recording analysis connections are separate. Supplying an API key does not change the credentials used for ordinary plan chat.

## Work history and meetings

**Work history** can estimate button clicks using macOS Accessibility and left-click counts for selected apps including Finder, Xcode, TextEdit, Preview, VS Code and iWork. Sampling can miss short clicks or identify the wrong nearby control. Only control roles and a small list of common command names can be added. Review the steps and use the guide, draft a step in chat or save a skill. Each external action retains its own review.

A separate opt-in remembers the last 3–15 selected app switches for seven days when you press **Stop**. Notes, labels and typing are excluded. Manage saved memories separately from the local log. In **Automatic skills**, prefix an alternative with `~` to include local sentence similarity. For instance, `release notes | ~summarize the changes` includes the exact first phrase and permits similar meaning for the second. Without supported local embeddings, literal matching still works. Changing a skill requires approval again.

A selected meeting app and an active default input device can suggest a call. Other apps may also be using the microphone. Verify consent before recording. Under **Voice**, select Google Calendar or Outlook, read events with the chosen connected account and optionally add a five-minute reminder. Microsoft 365 needs delegated Calendars.Read. Optional quiet stop ends an active meeting after three minutes without new recognized speech following the first phrase.

## Team work and devices

Update the independently hosted sharing service before using **Project sharing → Team board**. Use the existing named membership keys. Viewers can read. Commenters can post. Editors and owners can replace shared context, create daily tasks, claim work and complete their own claims. Owners can retire tasks. Completing a task sets the next due time 24 hours later. The board retains 100 recent messages and up to 50 tasks. Changed versions require a refresh.

An @APRIL post can be opened as an editable request. **Draft privately with APRIL** asks to send the shared context and up to 12 recent posts to the chosen model. Check that this is allowed by the team. Drafts stay in your chat unless you separately post a reviewed message. A mention or due time never launches unattended work using someone else's account.

**Pair with this Mac** allows sessions of 1, 4, 12 or 24 hours with the existing 0–20 message limit. The paired device can stop a still-running chat task that it started. Closing the page clears its display. Use **Stop pairing** on the Mac to revoke access. Automatic encrypted project sync supports 1, 5, 15 or 60 minutes while the Mac is open and idle.

## Deploying a captured build

Enter your own domain when exporting the website ZIP. Review the enclosed hosting guide for DNS and Caddy setup. The optional managed release configuration stages verified files in version directories on your Linux host. Compare the build digest with APRIL before activating a release. Activation requires the current digest and explicit confirmation. Selecting an earlier digest rolls back the site without rolling back application data. **Compare managed release** reads the public HTTPS release marker. A match checks the reported digest only. For password-protected sites, inspect the marker after signing in through your own browser.

No service is provisioned by installing APRIL. Hosting, DNS, account permissions and provider charges remain with the owner.
