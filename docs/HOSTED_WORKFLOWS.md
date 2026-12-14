# Hosted workflows for APRIL on Mac

For the optional isolated build runtime, scheduled commits, per-device job access and individual collaboration roles, read the [14 December setup and acceptance guide](DECEMBER_14_DESKTOP.md). The draft workflow below remains available without a coding runtime.

APRIL works locally without these services. Install or update the Mac app first. Choose only the services you need and use separate HTTPS origins, credentials and private storage for each. The repository supplies code and deployment examples. Provisioning, charges, account authorization and ongoing operations remain with the owner.

| Goal | Where to start | Required service |
| --- | --- | --- |
| Draft changes while away from the Mac | **Hosted read-only work → Draft GitHub changes on the worker** | [An updated worker](../REMOTE_WORKER.md) with read access to the chosen GitHub repository |
| Check for a change or a phrase until a limit | **Hosted read-only work → Limited watch** | The same worker, with an authorized model and any selected providers |
| Edit a shared text copy with someone else | Open an editor link and enable **Share my edits as I type** | [An updated sharing host](../deploy/sharing/README.md) |
| Find, submit or curate workflows | **Capabilities → Manage plugin packages → Discover workflows → Community marketplace** | [An independent catalog host](../deploy/marketplace/README.md) |

## Get a proposed change

1. Follow [the worker setup guide](../REMOTE_WORKER.md). Configure one server-side GitHub credential with the minimum read permissions for the target repository. Restart the updated worker and reconnect the Mac. The proposal and watch controls appear only for workers advertising support.
2. Enter a title, a specific task and an available model. Under **Draft GitHub changes on the worker**, enter the repository, branch, full 40-character commit SHA and one to eight paths. Include applicable project instructions and tests in your selection. **Use selected workspace HEAD** copies the selected local commit ID only. Verify that it belongs to the target branch.
3. Choose **Review source task**. Check the destination, entire prompt, file list and commit in the native dialog. Approval allows the worker to read these GitHub files and send their contents to the selected model. The worker uses its own credentials. Your local checkout stays on the Mac. Check material for sensitive content before approval.
4. Refresh the job list and **Import result into chat**. Check the proposed file changes and syntax results. Review the actual diff and test the change before publishing. Publication requires the Mac's separate GitHub access, a matching base and a fresh native approval. The app publishes to a new `april/review-*` branch.

The server checks the branch before and after reading. It accepts ordinary UTF-8 files totaling up to 100,000 bytes or explicitly listed missing paths. Changed commits, unverifiable blobs, protected paths, detected secrets, ambiguous replacements and overlapping spans stop the task. Secret detection is incomplete. A task can include up to 40 exact replacements and one tool-free model response. New files require confirmed absence. Edits cannot delete or rename files. Python parsing and JSON validation check syntax only. Repository commands, builds, tests and Git writes never run on this worker. An interrupted proposal needs a new review.

## Run a limited watch

Use a stable request that identifies the resource and fields to inspect. For example, ask for the status of a particular pull request and choose GitHub. Select an interval of at least five minutes. Set **Maximum checks** to 1–100 and choose a stopping rule. Zero with the default options retains the ordinary recurring schedule.

| Rule | When the worker stops |
| --- | --- |
| The limit is reached | Once the selected number of attempts has been consumed |
| Connected app evidence changes | After a complete baseline, when the normalized set of returned tool results differs. Requires at least two attempts |
| Connected app evidence contains text | When a returned text or number contains the supplied literal, ignoring case |

Every watch also stops at its attempt limit. A failed, cancelled or interrupted attempt counts and pauses the schedule. Inspect the receipt before enabling a paused schedule. An ended watch requires a new schedule. Missed intervals do not queue a burst of catch-up runs.

The comparison uses connected-app receipts. Model prose does not count. Known partial pages, errors, missing evidence or omitted receipts cannot establish a match or a new baseline. Volatile request metadata is excluded. Differences in tool selection, result ordering within a list or provider fields can still cause a change. Check the underlying records before acting.

To maintain continuity, explicitly enable inclusion of the previous completed brief. This sends up to 4,000 characters from the latest retained completion under the same account, schedule and job specification. The worker stores prompts, results and receipts. Each run uses plan allowance. Keep the server online and rotate credentials as needed. Results can be collected when APRIL is open. There is no server push notification or automatic reply to third parties.

## Co-edit a shared copy

Create separate viewing and editing links for a reviewed plaintext copy. Anyone holding the editing link can change it. Each editor opts into live sharing independently. The browser sends a changed span after a short typing pause. Visible tabs poll for new revisions and report recently active editing tabs. The server can merge separate changes across up to 100 live revisions. Concurrent insertions at the same offset follow server arrival order.

When a conflict appears, live sharing pauses and your draft stays in the tab. Download a backup, then load the saved version or keep your text and merge manually. **Save for everyone** publishes a manual resolution. Check the saved text before closing. A full manual save ends the automatic merge history for earlier versions. Revocation invalidates both links. It cannot recall copies already made.

Only the shared copy is collaborative. To bring work back into a Space, download it and review the local draft before saving. The site has no automatic access to Space history, account data, spreadsheets or presentations.

## Browse community instructions

Open your trusted marketplace origin in the system browser, read the full instructions and download a package. Use **Import package** in APRIL. Alternatively download the whole catalog and choose **Discover workflows → Load or share a plugin catalog → Load catalog file**. Matching bundled templates appear once. Compare the version, instructions, suggested providers and any installed changes before native approval.

Publication and installation are independent. Treat even curator-approved packages as unverified instructions. Select installed skills and connected tools separately for each message. No user account, provider grant or executable plugin is attached to a download. Removing a public listing leaves installed and downloaded copies intact.
