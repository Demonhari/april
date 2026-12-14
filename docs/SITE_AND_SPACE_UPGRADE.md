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
