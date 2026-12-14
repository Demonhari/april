# Moving a coding conversation

In **Coding workspace → Continue this chat on another Mac**, choose **Working tree** or **Staged snapshot**. Save an encrypted handoff, transfer the file using a service you trust and open it on the destination Mac with the same verified account and your passphrase. A mounted checkout can also be the target. Never share the password with the file.

Select a clean destination checkout at the exported commit before importing. Review the exact changes in the native window. The import creates a separate ordinary chat including all saved messages, their completion states, message attachments and generated images. Existing chats remain intact. The bundle omits project settings, approvals, credentials, the execution environment, tool history, temporary and private conversations. The saved conversation and code themselves can contain sensitive data.

The handoff uses scrypt and authenticated AES-GCM encryption. It carries the source branch, commit ID and one snapshot of eligible text changes relative to that commit. Import writes unstaged files and leaves branch refs, Git history and the index alone. It never fetches missing commits or executes project code. For a staged export, subsequent working tree edits stay at the origin. Resolve binary or file-mode changes separately. Limits include 5,000 messages, 48 MiB total, 100 text paths, 300,000 bytes per edited file and a 39,000-character review diff. An interrupted transfer may leave partial edits. Inspect the destination and use the checkpoint for previous contents. Newly added files remain after rollback and deleted files have hidden sibling backups.

## Comparing connected checkouts

In **Transfer a text edit or change set**, select either direction and compare. APRIL finds the unique common ancestor of the two commits using objects already present in either checkout. The list includes changes committed on the source branch plus current edits. Destination-only changes are left alone. Paths touched on both sides default to keeping the destination. Checking a conflict replaces its whole contents with the source version after review. Select both paths of a rename. This copies edits without a merge commit or branch switch.

## Publishing one pull request review

Enable GitHub reviewed actions on the Mac. For a pull request review job in Remote work, select **Prompt to post when ready**. APRIL checks that job every 30 seconds while open for up to one hour. For a finished job, choose **Approve and post original review**. The Mac obtains the original draft, then presents its exact repository, pull request, commit and comment in one native approval. Publication uses the first 12,000 characters and always submits a comment. To edit it first, use **Review GitHub comment**.

The watch is session-only and can be stopped. Approval is required separately for each exact comment. A changed head prevents publication. A declined or uncertain write is never retried automatically. Check GitHub before repeating it. The worker remains read-only. No GitHub Actions installation or repository secrets are needed.
