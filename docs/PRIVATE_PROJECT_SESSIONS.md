# Private project sessions

Use a trusted [Linux worker](INFINITY_UPGRADE.md) such as Project Infinity. Update the worker and Mac to the same revision, then reconnect in **Hosted read-only work**. The worker needs persistent storage, a read-only GitHub account, its own plan authorization, the compatible restricted Codex runtime and `allow_isolated_checks` enabled. Check your language toolchain on the worker separately.

## Start a project

1. Enter the title, instructions and model in **Hosted read-only work**. Under **Draft GitHub changes on the worker**, select a repository, branch, full commit and isolated check. Enable **Use all eligible project files**. Review the [project scope and new-file rules](STUDIO_AND_CONTINUITY.md#project-jobs-and-continuing-a-proposal).
2. In **One-time project session**, select **Keep check output and a diff preview on the worker**. Set 1–6 coding turns and 1–60 total minutes. Review the extra plan usage. If the selected command fails or a passing result cannot be verified, the next turn can attempt repairs in the same disposable copy. A confirmed zero exit ends the loop early. The deadline includes checkout and dependency staging.
3. Optionally select **Wait for phone approval before starting**. Choose **Review source task** and check the exact scope in the native confirmation. Existing jobs and schedules retain their original limits.
4. Open **Remote jobs and receipts**, refresh and choose **Inspect project checks**. The worker stores source fingerprints, exit codes, up to three matching command output excerpts per turn (last 1,600 characters when available) and up to 18,000 characters of the cumulative diff with project-relative paths. These previews may contain sensitive project data. Treat output as untrusted. A zero exit applies to the observed command and selected source only.
5. Import a completed job to review all returned files on the Mac. To continue, choose **Use this project and its proposed changes**. APRIL fills in the pinned project and previous job ID. Review your next instructions and settings, then submit a new request. The worker checks the current branch and reconstructs the completed proposal from its receipt. For sessions it also checks that the restored file digest matches the recorded final digest. Keep the original receipt until the new run has finished.

Each new job starts from a clean copy. Running processes, transient files and package state do not carry over. Interrupted jobs require a new review. The worker cannot publish to GitHub.

## Start from your phone

Configure the [independent device key](DECEMBER_14_DESKTOP.md#hosted-checks-and-phone-access) on a trusted HTTPS worker. A Mac SSH connection alone does not provide phone access. Keep the raw worker port private.

Open `/phone/`, enter the device key and select the waiting job. Review **Approved task and scope**. **Start approved run** releases that request once. You can stop a job from either device. A waiting request expires after 24 hours. Phone approval cannot change the prompt, model, command, repository or time limit. A changed device key invalidates pending approvals. This key also grants access to other hosted results. Use a separate worker account if those must stay private.

Refresh for progress during the job. If launch or cancellation appears uncertain, inspect the current status before acting again. A failed review, expired credential, missing runtime or moved commit can stop execution. Deleting a finished worker receipt does not remove previously imported local copies.
