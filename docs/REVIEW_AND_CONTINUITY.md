# APRIL review and continuity

Rebuild the desktop app with `./install.sh` on your Mac. Update your own optional worker, extension and marketplace separately from the same revision. The desktop build does not create servers, publish content or grant permissions. Each account retains its own local history.

## Transfer work across Git checkouts

In **Coding workspace → Isolated Git worktree**, connect the other checkout, select a copy direction, then choose **Compare all changes**. Both checkouts must share a base commit. The comparison covers current working files, including new source files. Select both old and new paths for a rename. When both sides changed, the destination wins by default. Select the conflicting path to take the source after reading the diff.

Review up to 100 ordinary text paths together. Refresh after any intervening edits. Binary or mode changes, diverged commits and oversized diffs need Git. The transfer creates a checkpoint before the first write. It adds new paths before archiving old ones. If a later path fails, inspect the partial result. Rollback restores captured text and preserves new files. Removed names have recoverable hidden sibling copies starting with `.april-recovered-`. Keep them out of Git commits.

## Review pull requests

- On an awake Mac, **GitHub studio → Watch repository** checks every five minutes for one, eight or 24 hours. It considers the first 50 open requests and caps the session at four reviews per selected hour. **Stop reviews** cancels the watch.
- For off-Mac drafts, configure an HTTPS worker using the [signed GitHub webhook instructions](../REMOTE_WORKER.md#authenticated-event-triggers). Use a separate read-only GitHub token and a job with a fixed model, a prompt, `providers: ["github"]`, `web: false` and no extra limits. Use this source object, replacing the repository name.

```json
{"provider":"github","repository":"owner/project","event":"pull_request","review":true}
```

The worker checks the signature, repository and open non-draft revision, deduplicates the PR number and head SHA, then reads a bounded diff. A moved head stops the review. The trigger accepts one new revision per five minutes. Review rejected deliveries in GitHub and redeliver when appropriate. No webhook can post a review. In **Hosted read-only work**, refresh, select **Review GitHub comment**, edit the draft and review the exact payload. The first 12,000 characters are offered for editing. Posting needs a separately authorized local GitHub connection, a fresh revision check and native approval.

## Inspect a running site

In **GitHub studio → Developer tools** choose **Inspect preview** for the current isolated preview. For a server you already run, first enable local preview access in Browser. Enter its loopback URL with an explicit port above 1023 and no query string. Choose **Open local app**, interact in the approved tab, then **Inspect local tab**. The session keeps up to 80 recent events. It reports console levels and positions, error types, request methods and statuses, timing and available Chromium performance counters. Headers, request bodies, URLs and console arguments stay out of the report.

**Watch local build** can also run the selected root's [april_api.py](CONNECTED_WORKSPACE.md#preview-and-edit-a-design) after separate approval. This uses two isolated offline containers. Each refreshed build gets a fresh database. Changes are checked every five seconds for up to 15 minutes. Keep server code outside static publication folders.

## Use a private hosted browser

The [ordinary host setup](CONNECTED_WORKSPACE.md) remains temporary and read-only. To enable interactive use, run `node host_browser.cjs --interactive` on your own dedicated graphical desktop. Keep the authenticated SSH forward private and verify the host. The server lasts up to one hour. A graphical desktop and its private viewing channel must already be available to you.

Open **Interactive hosting** and opt in before connecting. Approve each site. Use **Pause for password manager**, complete sign-in directly on the host and resume in APRIL. The browser host can see session data, forms and transferred files. Use only a trusted host. File transfers use native pickers. An approved download is held temporarily until you approve a destination.

To keep sign-ins, opt in separately and enter the verified host name. APRIL stores the encrypted profile on your Mac, separate from the local browser and other accounts and hosts. The name labels the profile. APRIL cannot verify where a manually created tunnel leads. To remove the local copy, choose **Forget remote sign-ins** for that host. Revoke any live sessions at the provider separately.

## Follow up and remember context

In **Responsibilities**, choose the adaptive cadence and a limit of one to 20 cycles. Review the evidence and allowance before starting. Each cycle uses two parallel Work chats and one synthesis. A complete synthesis can stop or choose a delay of 15 minutes, one hour, four hours or one day. A missing decision stops the cycle. The session requires an awake Mac. No connected apps, execution or pending attachments are included. Stop timed checks to end subsequent cycles.

In **Memory**, enable conversation recall and then the option to refresh context. A submitted turn can match recent messages in the same project, retrieval-enabled project files and completed reads of the selected connected app from the last 30 days. App indexing begins after opt-in. Reconnecting the app changes its identity. Disabling the option clears the read references and leaves the original chats and work receipts intact. Historical excerpts may be stale. Request a fresh read for changing information.

## Set up an independent worker

For an existing Linux host, including a private server such as Project Infinity, use the [Linux setup wizard](WORKSPACE_DELIVERY.md#keep-work-running-on-a-separate-machine). The optional AWS path provisions a new Ubuntu EC2 worker. Use Python 3.11+, Git, AWS CLI v2, SSH, an existing VPC with a public subnet, an EC2 key pair available to your SSH agent and one public administrator IPv4 address. Choose an exact compatible Codex release. Replace the placeholders in this command.

```sh
python3 scripts/provision_worker.py --stack AprilWorker --region REGION \
  --vpc VPC_ID --subnet SUBNET_ID --key KEY_NAME --address ADMIN_IPV4 \
  --codex-version X.Y.Z
```

The default command only prints a plan and the files selected from the current Git commit. Inspect the [provisioning code](../scripts/provision_worker.py) and pinned source before continuing. Adding `--create` requests a new CloudFormation stack after explicit cost confirmation. The plan uses a t3.medium, a 32 GiB encrypted root volume, a public IPv4 address and an SSH rule for your address only. Compute, storage, IP and traffic charges can continue after a failed install. Keep the stack name. Back up any retained jobs before removing the stack and its volume.

Verify the SSH host key against the instance console. The script transfers only selected tracked runtime files, installs requirements and opens the on-host setup wizard. Supply independent server credentials in the private terminal. Never copy desktop authentication files. The service listens on loopback. Use its SSH address in APRIL. Project checks still require an independently authorized read-only GitHub token and a compatible restricted runtime. If setup stops, inspect the existing instance and finish setup there. Do not create another stack blindly. A private SSH worker alone does not provide public webhooks, Office or device endpoints.

## Continue on another device

Use [encrypted account sync](CONNECTED_WORKSPACE.md#private-worker-and-recurring-work) for Macs. For a paired device, configure an updated HTTPS worker with a distinct device key and reconnect in APRIL. In a saved conversation enter a new request in **Hosted read-only work**, disable web and apps, choose a model and click **Share recent conversation and run next request**. Review exactly what will leave the Mac.

Open the worker's `/phone/` page with the device key. Select a completed shared result and expand **Shared conversation**. Review the displayed context and send a follow-up. The worker can continue while the Mac sleeps. Up to six completed exchanges are retained per handoff, limited to 6,000 characters per message and 18,000 total. Files and app grants stay behind. Mobile follow-ups use no tools.

For the original handoff, import into a separate saved chat. For replies in the same conversation, use [linked chat import](WORKER_UPGRADE.md) when submitting. Reimporting the same job opens the existing copy. Concurrent branches stay separate. This explicit handoff sends readable text to the worker, unlike encrypted Mac snapshot sync. A device key can also access other hosted results and cancel jobs. Revoke it on the server when no longer needed. Each follow-up stores its own context, so removing a parent receipt leaves existing child copies intact.

## Edit an Excel workbook

Use the updated [Office pane](CONNECTED_WORKSPACE.md#word-excel-and-powerpoint). Save a copy first. Choose **Add selected range** for each of up to 12 non-overlapping rectangles across worksheets. Each can contain up to 1,000 cells. The [combined selection](OFFICE_UPGRADE.md) must fit in 2,500 cells and 12,000 characters including formulas and addresses. Check for sensitive information before sending it.

Review the JSON draft, correct it if needed and approve the exact changes. Cells use zero-based coordinates within each range. Supported edits include literal values, bold, fill, number formats, SUM, COUNT, AVERAGE, MIN and MAX over preceding rows, and one line, pie or clustered column chart. Free-form formulas are blocked. APRIL reads the selections and supported formats again before writing. Excel can apply part of a batch if interrupted. Inspect the workbook before repeating any edits.

## Publish a site with member tools

Export a reviewed hosting package. For a new host configure the site domain and its `publish.` subdomain, then review the included HOSTING.md and Compose files. Run `python3 start_host.py` in a private terminal on that Docker host. Confirm the domain and access mode, save the generated codes privately and approve startup. The wizard preserves existing settings. Open **Website build and publication** in APRIL, read versions, review the first publication and check the live marker.

With member storage enabled, the host operator may supply `SITE_CONNECTIONS_JSON` in the private host environment. Map each consenting member's name to a separate `github` read-only token or `calendar` read-only Google access token. Recreate the storage service when rotating or revoking tokens. At `/_april/`, members can explicitly request up to ten assigned issue titles or upcoming event titles. The server authenticates the member and uses fixed provider endpoints. Only host trusted site code on this origin. These are operator-provisioned credentials. For individual member authorization, see [GitHub and Google Calendar setup](SITE_AND_SPACE_UPGRADE.md).

## Browse and extend workflows

See the [plugin guide](PLUGIN_PACKAGES.md) for the optional marketplace origin, curated MCP recommendations and built-in preflight, result and side-panel integrations. Installing a package never installs executable code or grants provider access.
