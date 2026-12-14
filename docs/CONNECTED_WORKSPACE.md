# APRIL connected workspace

Rebuild APRIL with `./install.sh` on your Mac. Update any optional worker or sharing server from the same revision. Account and browser connections stay opt-in. No cloud account, mailbox, server or subscription is created when you install APRIL.

See the [review and continuity guide](REVIEW_AND_CONTINUITY.md) for the new options and setup requirements.

## Preview and edit a design

1. Open **GitHub studio** in a saved chat. Choose a branch, folder and width. Use a compiled build if your site needs a bundler. Local stylesheets can import other stylesheets. Local deferred scripts, responsive images, picture sources and media conditions work offline. External resources and arbitrary development servers stay unavailable.
2. Expand **Design and annotate**. Choose **Select element**, click a non-editable element, then adjust text or background color, font size, padding, gap or corner radius. Undo individual adjustments or put the generated CSS in the composer. A drag marks a region and attaches the frame and coordinates to your draft. Review before sending. The preview resets on reload and leaves source files unchanged.
3. For an optional data service, use the [container setup](EXTENDED_WORKFLOWS.md) and place `april_api.py` in the selected root. Enable the offline API. One example counts visits.

```python
preview_db.execute("CREATE TABLE IF NOT EXISTS visits (n INTEGER)")

def handle(method, path, body):
    if path != "/api/visits":
        return {"error": "Unknown path"}
    if method == "POST":
        preview_db.execute("INSERT INTO visits VALUES (?)", (1,))
    return {"count": preview_db.execute("SELECT COUNT(*) FROM visits").fetchone()[0]}
```

The supplied SQLite connection lives inside the disposable API container. Finish any explicit transactions before returning. The client can use `fetch("/api/visits", {method:"POST", body:"{}"})`. The limit is 100 requests in 15 minutes. The combined JSON state and SQLite dump must fit 32 KiB. Keeping state across restarts requires **Save API and SQLite data for this revision on this Mac**. Storage is scoped to the signed-in account, chat and revision. Clear saved data from the same panel. The database stays out of shared links.

## Share a build

Connect an updated [HTTPS worker](../REMOTE_WORKER.md) with a trusted public hostname. A private SSH-only worker cannot serve links to other browsers. Forward the `/preview/` path and allow up to 650,000 bytes per POST on `/v1/previews` and `/v1/snapshots`. Keep HTTPS enabled and disable request body logging.

In **Coding workspace**, choose a built site with an index.html at its root. Click **Copy 10-minute preview link** and review the host, build and unavailable resources. APRIL bundles the static page and encrypts it on the Mac. The worker stores ciphertext. The viewer uses a key from the link fragment to decrypt the page in the recipient's browser. Trust the host serving the viewer code. Anyone with the complete link can view and save the content. Avoid sharing sensitive material. Refreshing requires reopening the original link.

Up to eight previews per account can be active. Each encrypted bundle is limited to 7.5 MB. **Revoke last link** works for the most recent link from this session and worker. Access ends ten minutes after the first block arrives. Expired records are collected on the next preview request. Revocation cannot retract downloaded copies. For a permanent site, follow [website publication](WORKSPACE_DELIVERY.md).

## Parallel code work

In **Coding workspace → Isolated Git worktree**, enter a folder name, select one to three copies and choose **Create and connect worktrees**. Choose an empty destination name under a separate parent folder. APRIL reviews the pinned Git commit and creates detached worktrees. Uncommitted changes stay in the original folder. Review each optional runtime independently and select connected folders in turn options.

When work stops, use **Transfer a text edit** to copy one existing UTF-8 file in either direction. Check the target path and diff. APRIL checks current hashes and saves a destination checkpoint. Use normal Git review for new files, renames and whole-branch merges. A partially created worktree is left for inspection.

## Private worker and recurring work

An always-on Linux computer, including a separately prepared Project Infinity host, can run the [private worker](WORKSPACE_DELIVERY.md). In the worker virtual environment, `python scripts/setup_worker.py --start` installs a loopback-only systemd user service. The system's user service manager must stay active after logout. Use the documented SSH connection for private jobs. Supply separately authorized server credentials. Renew them when required.

* **Hosted read-only work → Set up 30 daily briefings** fills in a 24-hour interval and a five-brief history. Review the prompt, selected sources, first run and maximum attempts before scheduling. Only completed results from this precise schedule and task are reused. Up to 4,000 characters of history are added, newest first. A failed run pauses the schedule. Check receipts or enable automatic import when APRIL is open.
* **Project workspace** supports pinned npm packages and separately approved pure Python dependencies. For a Python check, put an `april-wheels.json` object in the project root, mapping each exact wheel filename to its lowercase SHA-256 digest. Use at most 32 pure `*-py3-none-any.whl` files, including transitive dependencies. Include only packages that the coding agent is permitted to inspect. Stage them in the worker account's private directory. For example, set the shell variables below in your private operator session.

```sh
export APRIL_WHEELHOUSE="$HOME/.local/share/april-worker/wheels"
mkdir -p -m 700 "$APRIL_WHEELHOUSE"
mkdir -m 700 "$APRIL_WHEELHOUSE/$APRIL_OWNER_NAMESPACE"
```

Copy reviewed archives into that account directory, owned by the worker user. Existing services need the same absolute `APRIL_WHEELHOUSE` environment variable. Use **Stage Python wheels** and choose a Python check. APRIL checks the archive hash, layout, size and collisions before staging in the temporary workspace. The loader never runs pip or install hooks. Tests can execute dependency code in the restricted runtime. Networked private services and arbitrary environment secrets stay outside coding jobs.

## Account backup and collaboration

* In **Project sharing**, select **Sync account with worker** on each Mac. Enter the same strong passphrase. AES-GCM snapshots include ordinary saved and archived chats, projects and project files. Sign-in credentials, temporary and private chats and tool permissions stay local. The worker sees snapshot sizes, opaque names and device identifiers. The current limits are 32 snapshots and 128 MiB per account. Sync runs while APRIL is open and idle. Conflicts create copies and deletions stay local.
* Optionally include writing preferences, notes and active global memories. **Review profiles from other Macs** shows preferences and new memories for approval. Existing memory keys are preserved. Keep the passphrase safe. The worker cannot recover it.
* On the updated [sharing service](../deploy/sharing/), open a team project and choose **Ask across project files and discussion**. Review the query and the matching excerpts before sending them to your private chat. Search covers board context, published sources, up to 200 latest documents and 200 discussion entries. It returns up to eight excerpts.
* For shared APRIL spreadsheet and slide documents, enable live editing. Disjoint changes to the same revision can merge automatically. Overlapping edits and structural conflicts require review. This works on structured APRIL documents. For Office desktop files, use the task pane below.

## Browser

Use **Pause for password manager** on an approved tab in the local APRIL browser. Complete the sign-in yourself and select **Resume browser**. APRIL does not read your password vault. In the [Chrome or Edge side panel](../browser-extension/), **Annotate an element** lets you click a non-editable HTTPS page element and review its position and appearance. Escape cancels selection.

For a hosted session, use an isolated single-user machine with a firewall blocking internal networks, metadata services and private destinations. Use an unprivileged account and keep the Playwright endpoint on loopback. The server controls a real browser and sees page content. Never expose its port to the internet.

1. On the host, copy [host_browser.cjs](../scripts/host_browser.cjs) into a separate directory. Install the Playwright version pinned in [requirements.txt](../requirements.txt) there with npm. Install Chromium with `npx playwright install chromium`. Use a host that supports the Chromium sandbox.
2. From a private terminal on the Mac, connect with `ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:18768:127.0.0.1:18768 user@your-host`. Verify the SSH host identity. Run `node host_browser.cjs` on that host. Keep this terminal private.
3. Disable any active APRIL browser. Choose **Use my hosted browser** and enter the one-hour session key in the native dialog. Select Browser for a message. Requests are restricted to GET and HEAD with native origin and action review. File transfers, local sites, stored sign-ins and typing are disabled. Disconnect in APRIL and stop the server with Ctrl+C.

See [Playwright server options](https://playwright.dev/docs/api/class-browsertype#browser-type-launch-server) for operating requirements.

## Word, Excel and PowerPoint

Use your own trusted HTTPS worker. Create an independent Office key with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` in a private terminal. Store the key privately. Compute its digest with `python3 -c 'import getpass, hashlib; print(hashlib.sha256(getpass.getpass().encode()).hexdigest())'`. Add only that hex digest as `office_key_sha256` on the intended worker account. Restart the service.

Generate the manifest with `python3 office_pane.py https://worker.example.org APRIL.xml`, substituting your own origin. [Sideload the manifest](https://learn.microsoft.com/office/dev/add-ins/testing/sideload-office-add-ins-for-testing) where supported. The pane needs Microsoft's Office.js service. Enter the separate Office key, read the current selection, review the text, submit, check the draft, edit and choose **Replace selection**. The job is retained on the worker. It runs without connected apps or web search.

Word and PowerPoint use the host's plain text selection APIs. Formatting can change. The single-cell Excel editor rejects formula-like replacements. The separate [workbook editor](REVIEW_AND_CONTINUITY.md#edit-an-excel-workbook) supports multiple sheets and typed operations. Only the Office draft API accepts this key. Remove the digest and restart the worker to revoke access.

## Signed catalogs and email

* For a new publisher key, run `python3 scripts/sign_catalog.py ~/.april-publisher.pem catalog.json signed.json --generate` in a private terminal. Protect the passphrase. Omit `--generate` on later releases. Distribute the printed SHA-256 fingerprint independently of the file. Recipients can supply the fingerprint during import. For managed deployment, set `APRIL_WORKSPACE_CATALOG` to an allowed public raw GitHub or Gist URL and `APRIL_WORKSPACE_PUBLISHER` to the fingerprint in the app's launch environment. Choose **Load signed workspace catalog**. A signature establishes continuity with the pinned key. Each package and tool grant still needs review.
* To create a random assistant address on your verified domain, follow [the inbox provisioning steps](../deploy/remote-worker/EMAIL_SETUP.md). Incoming email, outgoing owner replies and DNS each require explicit setup. No mailbox or provider credentials are included.
