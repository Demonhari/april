# Workspace delivery and continuity

Rebuild APRIL on each Mac using `./install.sh`. Upgrade any worker or team server separately. No new service starts on sign-in. The following controls supersede the corresponding sections in older guides.

## Publish a workspace directly to GitHub

In **Coding workspace → Publish the workspace changes**, select the repository, base branch and either staged or current disk changes. **New review branch** remains the default. Choose **Update base branch directly** to commit straight to a branch such as `main`. Inspect the destination, file diff and available check receipts, then approve the native confirmation once. This can trigger production automation without a pull request.

The reviewed source and local HEAD must still match the capture. GitHub checks the expected branch head when creating the commit. Branch rules and token permissions apply. For executable files, permission changes or more than 8 MiB of new file contents, use a review branch. The local checkout stays unchanged. Check the returned GitHub commit before syncing your local changes. For an uncertain outcome, inspect the branch before trying again.

## Preview a project

Set up the [isolated preview](EXTENDED_WORKFLOWS.md) and open **GitHub studio**. Try desktop, tablet and phone widths. The browser changes the page layout inside the preview. It does not emulate a mobile operating system. The packager resolves local modules, including literal dynamic imports and simple constant paths, and rewrites local CSS assets. Build the project first if it uses package imports, generated paths, external resources or a framework that requires its own server.

For a small offline backend, add `april_api.py` at the selected project root and enable the separate API container. This example works with an exact `<template id="april-server"></template>` placeholder in the HTML and a page script that calls `fetch('/api/counter', {method: 'PATCH'})`.

```python
def render():
    return f"<p>Visits so far {int(preview_state.get('count', 0))}</p>"

def handle(method, path, body):
    if path != "/api/counter":
        return {"error": "Unknown route"}
    if method == "PATCH":
        preview_state["count"] = int(preview_state.get("count", 0)) + 1
    return {"count": preview_state.get("count", 0)}
```

The optional `render()` function supplies startup HTML. The required `handle` function accepts GET, POST, PUT, PATCH and DELETE under `/api/`. The container has the Python standard library, no outbound network, 100 requests and 15 minutes. Keep request JSON within 8 KiB, results within 64 KiB and calls under three seconds.

Use the supplied `preview_state` dictionary for up to 32 KiB of JSON. **Save API and SQLite data for this revision on this Mac** retains it across previews for the same signed-in account, chat and revision. Leave the box off for a disposable session. Close the preview and use **Clear this chat’s saved API data** to remove stored revisions. Keep sensitive data out of a preview. Website publication excludes this Python runtime and its state.

## Keep work running on a separate machine

Use a trusted Linux account on an always-on host, for example your own Ubuntu server. For systemd setup, use an ordinary user with a running user manager, a stable checkout path without spaces, Python 3.12 and an interactive terminal. From the repository root run

```sh
python3 -m venv .worker-venv
.worker-venv/bin/python -m pip install -r requirements.txt
.worker-venv/bin/python scripts/setup_worker.py --start
```

Enter the owner namespace shown in **Hosted read-only work**, permitted model IDs, a new random worker key, and a separately authorized server token. Preserve the worker key for the Mac. Never copy browser or Mac Keychain credentials. For project checks, install the [restricted runtime](../REMOTE_WORKER.md) first and supply read-only GitHub access. The wizard saves private configuration under `~/.local/share/april-worker` and starts a loopback service on port 8769. Omit `--start` to prepare configuration only. Check user service persistence on logout and reboot with the host administrator. Expired authorization requires renewal.

Set up SSH key access and verify the host key independently. Connect from APRIL with `ssh://user@hostname` and the independent worker key. Approve a remote job or schedule, then inspect its receipt. Only submitted remote work can continue while the Mac sleeps. Local Mac actions still need an awake Mac.

Under **Draft GitHub changes on the worker → Project workspace**, pin a revision, leave the previous job blank and choose **Save setups on → Connected worker**. Save a unique name. Other Macs connected to that account can load the same setup. Each owner can keep 30 immutable setups. Loading a setup never launches it. Every job gets a clean working tree.

Verified public npm archives can be reused across builds. The cache checks SHA-512 again on read and bounds stored payloads to 384 MiB. The Mac default is `~/Library/Caches/APRIL/verified-npm`. Set `APRIL_DEPENDENCY_CACHE` to a private absolute directory or an empty string to disable caching. No live process, private package or workspace is preserved in the cache.

For optional email replies, configure [verified inbound mail and the owner-only sender](../deploy/remote-worker/EMAIL_SETUP.md#optional-owner-only-replies). The sender is separate and off by default.

## Work history and recordings

* Enable **Work history** and choose the supported Mac apps to observe. Optional context includes document titles and up to three visible labels or headings. Search by app, window or steps. Review the captured text for sensitive information. Recording avoids keystrokes and editable field values.
* To reuse a demonstration, select the desktop apps for Work, enter **Goal for this run**, then use **Review and run in selected Mac apps**. APRIL uses the recorded steps as guidance for up to four segments or 20 minutes. It checks the current app and requires review for actions. This is guided execution, with no blind replay of coordinates.
* In the composer choose **Recording → Review local evidence**. FFmpeg and FFprobe inspect the selected file. For speech, select the language and enable on-device recognition for up to five minutes. Video provides up to four frames. Inspect the evidence, choose **Ask in chat**, and approve sending it to an eligible chat model. This path sends only the reviewed evidence and question. Full recording analysis, live voice and image generation retain their separate connection requirements.

## Sync and shared history

* In **Project sharing → Automatic encrypted sync**, select a synced folder and use **Sync all projects and ordinary chats** on each Mac. Use the same account, folder and passphrase. New projects, archived chats and unfiled conversations are included. Sync runs while APRIL is open and idle. Concurrent edits can create conflict copies. Deleting a local chat does not delete remote snapshots. Temporary chats, credentials and global memory are excluded. Check file limits before using this for a large history. Each project or unfiled group supports up to 200 chats, 5,000 messages and 48 MiB.
* Upgrade the [sharing server](../deploy/sharing/) and open **Project sharing → Team board**. Owners and editors can review and publish an excerpt from a completed chat, document or selected text file. Up to ten sources of 12,000 characters each can be shared. The owner can remove a source. Use **Suggest relevant sources** and inspect up to three selections before asking privately. Only the published text is shared. Other chats and original files remain local.

## Review GitLab merge requests

The default host is GitLab.com. To use your own instance, set `APRIL_GITLAB_ORIGIN` to an HTTPS origin such as `https://gitlab.example.org` in APRIL's launch environment and restart. Use a DNS name without a port or subpath. Check the displayed host before supplying credentials.

Enter the namespace and project in **GitHub studio → GitLab requests**. Read with a scoped `read_api` token in the native prompt. Select an open merge request and use **Review new revisions** for a five-minute watch interval, up to four reviews in an hour. Reviews use plan allowance. To publish, choose **Review and post note**, inspect the exact note, confirm the target and supply a separate token with `api` access. APRIL rechecks the head immediately before posting and identifies the reviewed revision in the note. GitLab can still change concurrently. Check the discussion after an uncertain result.

## Publish and roll back a website

1. In **Coding workspace → Website build and publication**, select the built site folder. Prepare a handoff for your domain, audience and optional member service. Use **Save website handoff ZIP**.
2. On your own Docker Compose host, unpack the ZIP and follow its `HOSTING.md`. Set DNS for the site and `publish.<your-domain>`. Keep the generated publisher key private and set `RELEASE_KEY_HASH` to its SHA-256 digest. Use separate member keys when required.
3. Start the gateway with `docker compose -f compose.yaml -f compose.publish.yaml up -d --build`. Wait for both HTTPS endpoints to work.
4. Back on the Mac, select the same domain, **Read versions**, then **Review live publication**. Approve the exact build and target. A changed active version requires a fresh review. Inspect the live site before sharing it.
5. For a previous release choose **Review version switch**. The gateway keeps up to 32 versions. Switching versions changes static content only. Accounts, uploads and database changes need their own backups.

The domain, server, TLS connectivity, plan access, provider accounts and any usage charges remain under the operator's control. No cloud resources are provisioned by installing APRIL.
