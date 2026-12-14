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

## Continue coding from the phone

Update both the worker and the Mac, then reconnect. A project still allows a single run by default. If you want to request more changes while away from the Mac, enable **Wait for phone approval** and choose one to three extra runs before reviewing the project. The Mac confirmation includes the total possible coding turns and minutes. Anyone with the device key can give new instructions within that scope and spend the corresponding plan allowance.

1. On the phone, open the completed run. Inspect the check output, diff and proposed file contents. A completed run may still have failing tests.
2. Under **Continue from this proposal**, enter your instructions or choose **Draft a repair request** and edit the draft. Include all additional requirements. The new run restores the proposed files and takes the new instructions. It does not inherit the previous conversation or a running process.
3. Select **Review and run follow-up**. Check the model, commit, repository path, dependency options, test command and time limits before confirming. The worker uses the same settings and verifies the restored files against the previous result. A moved branch or changed receipt stops execution.
4. Each completed proposal allows one next run within 24 hours of completion, subject to the remaining count. If confirmation is interrupted, refresh the job and look for **Open next run**. Removing or cancelling the next run does not restore the grant. Keep the parent receipt until the child finishes.
5. To stop further requests, refresh **Remote jobs and receipts** on the Mac. Choose **End remaining phone runs** on the latest completed job. This retains the proposal. Cancel any job already in progress separately. The device key still grants access to other worker features. Rotate it on the worker to revoke that access.

GitHub writes require separate review on the Mac. A device approval cannot publish a branch, edit a remote file or authorize a new repository.

## Publish a completed project from the Mac

1. Connect GitHub on the Mac, enable reviewed writes and open a regular saved chat. In **Remote jobs and receipts**, open a completed one-time project run pinned to a commit. The final worker command must have returned zero on a project with changes.
2. Enter a commit message, choose **Compare with GitHub** and approve downloading the pinned source. APRIL reconstructs the eligible files and checks their digest against the final worker receipt. If the base moved, review a fresh run.
3. Inspect the repository, branch, base commit, command, omitted file count and exact diff. A successful worker check covers only the selected snapshot and command. The Mac has not rerun that command.
4. Choose **Approve new review branch** and confirm on the Mac. This creates a new `april/review-*` branch. Use **Check CI and prepare PR** to continue. Opening or merging a pull request is a separate decision.

A review expires after ten minutes and can be used once. Changing the worker or GitHub connection requires a new review. If publication cannot be confirmed, check GitHub for the exact branch before trying again. The worker and phone never receive the Mac's GitHub credential.
