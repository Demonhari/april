# APRIL desktop update, 13 December 2026

This guide covers the latest source on the desktop branch. Rebuild or update the installed Mac app to pick up the changes. The extension and the sharing site are separate, optional installations.

## Publish the changes you reviewed

In **Coding workspace**, choose the project root and use **Git changes → Refresh Git diff**. **Comment on block** adds the path, block heading and your note to the coding task draft. It does not run the task or post to a pull request.

**Review workspace diff** now has two source choices.

| Source | What the review includes |
| --- | --- |
| Saved workspace | Eligible files as saved on disk. This includes staged additions, the destination of a rename, unstaged edits and eligible untracked files. |
| Staged changes only | Eligible file bytes and modes in the Git index, including partially staged text. Subsequent edits on disk stay out of this review. |

Renames appear as deletion and creation. Git must have a local base commit and a complete checkout. Resolve conflicts, intent-to-add placeholders and unsupported path changes in Git first. Bounded reviews still exclude protected files. Small text hunks can be staged from APRIL. Other changes can be staged in a Git client before reviewing in APRIL.

A previous test result applies only if the captured source matches. The new fingerprint format deliberately invalidates older incomplete snapshots. Run verification on a checkout matching the intended publication if its results are missing. Changes inside ignored dependencies or on an external system remain outside this check.

- **Commit staged changes locally** requires an author, email and commit message. Review the exact proposal in the native dialog. It creates a new local `april/review-*` branch. Your current branch, index and working files stay in place. The author details become part of the commit. This operation does not push or sign it.
- **Publish** uses the separately configured GitHub connection and a fresh review branch. Check the base, files, diff and test evidence before approving. Merging is a separate decision.
- Under **Published work**, select a publication and choose **Watch CI for up to 10 minutes**. APRIL reads the recorded commit every 20 seconds while the dialog is visible, up to 30 checks. Closing the dialog stops monitoring. A missing result, a partial response or a set of exclusively skipped or neutral checks cannot establish a pass.

## Work on several questions

1. Open **Running tasks → Run parallel chats**. Enter two or three distinct requests. To compare sources on the web, select the web option and set any allowed domains in Turn options.
2. Approve the requests and model together. Each request uses the selected account's plan and creates a saved conversation. Composer attachments, selected private apps and local execution permissions stay out of the group. The existing four-task global limit applies.
3. Open a chat to follow up or stop it independently. To compare results, open an idle saved chat with a blank composer. Choose **Show recent groups → Combine completed replies**. Inspect the unsent draft before submitting it. The draft includes up to 5,000 characters per completed reply and marks truncation. Deleted or archived chats are excluded.

**Turn options → Draft plan from my message** requests a text-only plan using your selected account. Edit it before starting research. To change an active saved web task, open **Running tasks → Adjust an active web search**, select the task and review the domains and focus. A blank domain list removes the domain filter. In-flight searches may finish. The new filter applies when the running task processes the correction. Other app permissions stay unchanged.

With conversation recall enabled, a request to resume work searches up to 240 completed exchanges from other chats in the current project. It can select up to three excerpts to cover distinct named topics. A generic continuation uses the latest eligible exchange. Treat historical replies as context and verify any claims before acting.

### Stop a recurring check when it succeeds

In **Scheduled work**, choose a repeat interval and at least one connected app, then set **Maximum runs** to 1–100. Zero retains ordinary scheduling. Leave **Optional match** blank to establish a baseline and stop on changed evidence. A literal match stops on matching result text, ignoring case. Use at least two runs to detect a change. Attempts count when claimed, including failed or interrupted reads. A watch that reached its limit or stop condition needs a new approval for more work.

This is local scheduled work. Keep the Mac awake and signed in, with APRIL running or its separately enabled background agent available. A check without usable evidence cannot confirm a match.

## Voice, app windows and recordings

- In a caption-enabled voice session, review a spoken request, choose a **Running chat** and select **Send as a correction**. A native review confirms the exact text and target. Once used, that caption cannot be submitted a second time. No new tool grants follow the correction.
- Enable a Mac app in **Capabilities → Selected Mac apps**. Choose **Attach app window + text** or press **Command–Shift–I** while APRIL has focus. Check the named window before approving. The screenshot may contain visible secrets. The accessibility text may include off-screen content. Remove either attachment before sending if necessary. macOS Accessibility and Screen Recording permissions are required.
- In **Voice**, open **Transcribe part of a video or audio file on this Mac**. Enter a starting second and length of 1–300 seconds. Select a local file, review the transcript and add the text to your draft. The original recording stays out of this operation's model requests. This uses FFmpeg and FFprobe available to APRIL, plus an installed Apple on-device speech language. Supported streamable files include MP4, MOV and M4V up to 128 MiB or ten minutes, and WAV, MP3, M4A, OGG and WebM audio up to 32 MiB or twenty minutes. Both size and duration limits apply. Only the first audio track is decoded. Visual events and non-speech sounds need separate review.
- Images, real-time audio and direct recording model analysis retain their own service connections and billing. No switch to a separate paid API happens automatically.

## Chrome or Edge side chat on the same Mac

1. From a trusted checkout open the browser's Manage Extensions page. Enable developer mode, choose **Load unpacked** and select the [browser-extension](../browser-extension) directory. Copy the 32-letter extension ID.
2. From the repository root run the command for your browser. Replace `EXTENSION_ID` with the exact ID. Use a stable installed Python 3 interpreter whose path contains no spaces.

```sh
python3 scripts/install_sidechat.py chrome EXTENSION_ID
python3 scripts/install_sidechat.py edge EXTENSION_ID
```

3. In APRIL select a model, then **Capabilities → Enable side chat**. Enable it again after restarting or signing out.
4. On an HTTPS page select text, click APRIL's toolbar button, then choose **Use tab selection**. Review the origin and edit the excerpt, which is limited to 5,000 characters. Enter a question and click **Review in APRIL**. You can also ask a question without including the tab.
5. Approve the prompt in APRIL. Use **Check reply** and review release of up to 12,000 characters in a second native dialog. A pending reply expires after 30 minutes. The saved conversation remains available in APRIL. **New chat** clears the panel.

The host is bound to the chosen extension ID and a same-user session socket. It has no HTTP listener. No browser cookies, passwords or browsing history are imported. Text copied from a signed-in page may contain private information. Remove it before approval. For individually approved active-tab navigation, see [Browser controls](BROWSER_UPGRADE.md).

To uninstall, disable side chat, repeat your install command with `--remove` appended, then remove the browser extension. Remove the old registration before changing the extension ID.

## Documents, analysis and connectors

- In a Space workbook open **Analyze two columns locally**, select X, Y and the first data row, then **Plot and calculate**. Review the numeric pair count and excluded rows, slope, intercept, correlation and R². Blanks, text and booleans are excluded as pairs. A selected formula that cannot be calculated locally blocks the analysis. The plot clears on edit. This path requires no container or remote call.
- The formula preview supports `CORREL`, `RSQ`, `SLOPE`, `INTERCEPT`, `FORECAST` and `FORECAST.LINEAR` with matching range shapes. Constant X values cannot determine a slope. Correlation and R² are undefined for constant Y. Export still writes validated spreadsheet formulas. Check results in the target application.
- For a reviewed Word copy, ask APRIL to replace a unique phrase in a specific paragraph. The replacement takes the first matched run's style. Plain surrounding runs retain their formatting. Fields, hyperlinks, objects and ambiguous matches require manual editing.
- For a reviewed PowerPoint copy, identify three to twelve uniquely labeled text boxes on one slide. Ask to distribute them horizontally or vertically. The outer edges and box sizes are preserved when there is room.
- **Plugin packages → Discover workflows** includes ClickUp and Linear handoffs, Render deployment review, Slack and Notion decision logs, document version comparison and Gmail reply drafts. Choose **Review template**, check the full instructions, then approve installation. Installing a template grants no access. Select configured provider tools separately for each use.

## Share a reviewed copy

Encrypted project exchange remains available. For an expiring browser link, first configure the [optional sharing host](../deploy/sharing/README.md). No service starts in the desktop app.

1. Open project sharing and select **Save chat sharing copy** for an ordinary idle conversation, or open a saved Space revision and choose **Save sharing copy** in the discussions panel. The native dialog warns that the resulting text file is plaintext. It can include private content. Completed message text is copied without binary attachments. Space items with embedded image copies are excluded.
2. Inspect the file and remove private data. On your own sharing host, enter the publisher key, load the file, set an expiry and choose whether to create a second, editable link. Review the text and confirm publication. Never distribute the publisher key.
3. Send the appropriate link yourself. Anyone with it can copy the content. Editors can save revisions or choose **Share my edits as I type**. Visible viewers and live editors refresh about once a second. Separate live edits merge automatically. Overlaps require comparison. Review a collaborator's changes before accepting them.
4. Download the displayed text. For an eligible Space item, **Load shared edits** opens a validated, unsaved draft. Inspect it and save a new revision or discard it. An exported conversation is a snapshot and does not synchronize chat history.
5. Use **Manage existing links → Revoke** to invalidate both links. Revocation cannot recover downloaded copies.

## What remains separate

Follow the [hosted workflow guide](HOSTED_WORKFLOWS.md) for worker proposals, recurring watches, live text copies and public workflow catalogs. The owner must provision each service. Managed coding machines and a shared identity service remain outside this release. Optional provider features, enterprise permissions and billing require the owner's accounts. Restricted local execution and separate hosted read-only workers keep their existing boundaries. The desktop app remains macOS-only.

Use [the acceptance checklist](../ON_MAC_ACCEPTANCE.md) to verify actual Mac permissions, browser registration and live services. Offline fixtures cannot establish model quality, latency or subscription parity.
