# Member connections and Space reviews

## Let site members connect their own accounts

Export the application hosting package and follow its HOSTING.md instructions.
Use a dedicated HTTPS origin with trusted scripts and a separate member code per
person. A static host alone cannot run these features. Keep the service on its
private Compose network. Disable logging of request bodies, authorization
headers, callback queries and cookies on any additional proxy.

For each provider, use a dedicated client and put the two environment variables
in the host's private configuration. Replace `site.example.org` with your domain.

| Provider | Configuration | Registered callback |
| --- | --- | --- |
| Google Calendar | Enable Calendar API. Use a web client with `SITE_GOOGLE_CLIENT_ID` and `SITE_GOOGLE_CLIENT_SECRET`. | `https://site.example.org/_april/oauth/calendar` |
| GitHub | Use a GitHub App with read-only issues access to approved repositories. Set `SITE_GITHUB_CLIENT_ID` and `SITE_GITHUB_CLIENT_SECRET`. | `https://site.example.org/_april/oauth/github` |

Rebuild the service after changing the configuration. Existing operator-set
`SITE_CONNECTIONS_JSON` entries take precedence for the corresponding member
and provider. Remove that entry to enable the member's own authorization flow.

1. Sign in with your member code at `/_april/`. Select **Connect**, review the
   requested permissions on the provider page and return in the same browser.
2. Sign in again. Choose **Read** to fetch up to ten upcoming primary calendar
   event titles or assigned GitHub issue titles. The host can access provider
   data within the granted permissions. Connect only to a trusted operator.
3. **Disconnect** clears the member's token and asks the provider to revoke it.
   Revocation may affect other sessions using the same app. Check the provider's
   settings if revocation fails or if the local grant has already expired.

The five-minute authorization flow uses PKCE, single-use state, a secure
browser cookie and separate callback paths. The server retains the grant in
memory for this member across browser sessions for up to one hour. Signing out
clears the page. Restarting the single storage process discards grants.
Expiry and restart leave provider-side consent in place. There is no background
refresh. For setup details see the
[GitHub App guide](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app)
and [Google web client guide](https://developers.google.com/identity/protocols/oauth2/web-server).

## Restrict a sharing copy to named accounts

Configure `APRIL_TEAM_ACCOUNTS` following [the sharing guide](../deploy/sharing/README.md).
In the sharing host, select **Require a named team account** before publishing.
Under **Sharing permissions**, enter an exact team account name and choose
view, comment or edit. Deliver the individual link privately. Keep the account
key separate. A team project role grants no access to a copy by itself.

Open the invitation on the web or use **Load from link** in Space. Enter the
key issued by that same sharing host. The server checks both the link and the
account on every read, comment and edit. The browser holds the key in memory
until the tab closes. APRIL desktop asks again for each exchange. Changes from
Space require review before a publish. Revoking a person's invitation stops
future access. Revoke old invitations before reassigning account names.

The sharing host holds plaintext. Recipients can retain copies. Ordinary
sharing links remain transferable. To restrict an existing copy, create a
new restricted copy and revoke the original.

## Request a revision from a discussion

Write `@APRIL` in a review note, reply or shared comment. Open the discussion
or load the shared revision in Space. Choose **Review @APRIL request** on the
relevant comment. Edit the proposed request, review and save any pending
changes, then choose **Prepare revision message**. Inspect the chat draft and
linked excerpts before sending. A mention alone never invokes a model,
publishes changes or resolves the thread.

## Refresh a draft from scheduled work

1. In **Schedules**, create a regular read-only task. For example, ask it to summarize new release issues each morning using your selected GitHub account. Confirm its instructions, access and timing. The task runs on an awake, signed-in Mac. Existing task usage and permissions apply.
2. In Space, open a saved Markdown page, workbook or deck without embedded images. Open **Scheduled drafts → Check scheduled drafts**. Choose an enabled schedule between runs. Daily briefings, memory profile updates and responsibility checks have separate private sources and cannot be linked.
3. Choose a destination. Append a report to the saved page, replace the page text, add a report worksheet, or replace the speaker notes on a selected slide. Select 1–20 completed results and choose **Review schedule link**. Confirm the source and destination in the native window. A new link replaces the existing link for this item.
4. Each completed result refreshes the pending draft. Open Space or refresh the list to see the **scheduled draft** label. Use **Check scheduled drafts → Open latest draft**. Review the report in the editor, then save or discard. Check the original scheduled conversation for evidence and coverage. Completion alone does not establish that an app was read or that every claim is current.
5. **Unlink schedule** ends this connection. It leaves the schedule and previous conversations intact. Saving or restoring a different revision also ends the link. Link again for further updates.

Only the latest result within the chosen count is offered. APRIL records a reference and fingerprint in the local database. The link does not make a new model request or publish an item. Discarding a draft leaves the result available until removed or replaced. A deleted, archived, moved or edited source can become unavailable. Changing the approved app account or schedule settings may require a new review. A saved revision becomes an independent copy. Check for private data before sharing it.

For a refreshed dashboard, ask the scheduled task to return a single XLSX workbook or PPTX presentation in an `april-artifact` block. Select **Replace workbook** or **Replace deck** as the destination. APRIL checks that the result contains exactly one matching artifact, validates its structure and formulas, and keeps your local title. The task has no automatic access to the target item. Include the desired layout in the schedule instructions. Review the whole replacement before saving.

Reports can contain up to 24,000 characters. Slide notes accept up to 5,000 characters. Workbooks preserve each report line as literal text, splitting lines longer than 500 characters over several rows. Existing document, sheet and cell limits still apply. An oversized result still counts toward the link limit. See the original scheduled conversation if a report does not fit.

## Work together in the Space editor

1. Configure a [sharing host](../deploy/sharing/README.md) on a dedicated HTTPS origin. In Space, save a Markdown page, workbook or deck without embedded images. Under **Review notes**, use **Save sharing copy**. Read the plaintext file before publishing it from the hosting page. Create a separate invitation for each person.
2. On the Mac, open a saved item of the same kind. Expand **Live collaboration** and choose **Join from invitation**. Check the host before you allow reads. For a named account, enter the team key issued by that same host. The host stores the shared copy as plaintext. The Mac keeps invitation credentials in native memory for the session.
3. APRIL loads the shared version as a draft. While Space is visible, it checks the host every three seconds for up to 15 minutes. Finish your current edit and move focus outside the editor so it can display incoming changes. The active editor count includes recent editing tabs and Mac sessions.
4. Each publish requires a separate **Review and publish draft** confirmation. Inspect both versions and the destination. APRIL checks the server revision and only sends a replacement if you approve it. Local sources and review history stay on the Mac. If publication is uncertain, check the host before editing again.
5. **Disconnect** ends the session and keeps the draft in the editor. **Save revision** saves the draft locally and ends the session. **Discard edits** returns to the saved local copy. Switching items and closing the Space window end live checks.

Markdown pages combine edits to different lines. If both people change the same passage, the editor pauses for review. Compare concurrent edits manually for pages over 2,000 lines. Workbook cells merge independently by position. Slide edits merge by field, including table cells, chart labels and values, metrics, text styles, and the size and position of custom elements. Review the result if rows, elements or slides moved. Position-based matching cannot identify every reorder.

For up to 50 conflicting cells or slide fields, select the shared values to keep and choose **Combine selected fields**. Other options keep your conflicting values, load the shared version or disconnect with your draft intact. Changes to document structure and invalid combined layouts or formulas require manual comparison. Publication always needs separate approval.

With a named comment or edit invitation, type a note in **Comment on shared revision**. Choose **Review and post comment** and confirm the host, invitation label, revision and text. Shared comments can be read by other participants with discussion access. The note applies to the shared version shown, independent of local unsaved edits. If delivery is uncertain, check the discussion before posting again.

## Apply a suggestion without sending a message

Add one of the following notes to the current revision, either in the Mac discussion or from the sharing page with a named comment or edit link.

- `@APRIL set sheet 1 B2 = 42`
- `@APRIL set slide 1 title = December review`
- `@APRIL set slide 2 bullet 1 = Review next steps`

In Space, choose **Preview suggested edit**. Check the target and old and new values. Choose **Apply to local draft** if the change is correct. This step neither calls a model nor saves or publishes a revision. Sheet and slide numbers start at one. Cell edits preserve supported number formats and keep text starting with an equals sign literal. Existing formulas require editing in the grid. Slide suggestions can also target a subtitle or speaker notes. For a general request, use **Review @APRIL request** and inspect the proposed chat message before sending.
