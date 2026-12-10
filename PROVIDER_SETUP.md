# Registered provider connections

APRIL supports registered-provider OAuth alongside existing manual read tokens.

In APRIL 2.2, **Setup** provides provider-specific registration guidance and
explicit **Check connection** actions. A check performs one fixed read, returns
content-free health/timing information and records the current connection
identity. Opening Setup alone does not send provider requests. A successful
probe establishes that read only; it does not certify all scopes or write access.
The application does not supply provider registrations or tenant approval.
Register an app you control, save its configuration locally, then open
**Connected apps → Provider sign-in → Sign in with registered app**. APRIL uses a
native file picker and secure storage; client secrets and tokens never enter the
conversation or WebView.

**Save setup template** creates a JSON template with `provider`, `client_id` and
`callback_port` (default template port `8769`). Microsoft additionally accepts
`tenant`; Notion requires `client_secret`. Register the exact callback matching
your chosen port. A port of zero asks the OS to choose a port and is suitable only
if the provider permits variable loopback ports.

| Provider | Registration and callback | Read access | Optional reviewed writes |
| --- | --- | --- | --- |
| Slack | Public desktop user OAuth app with PKCE enabled. `http://localhost:8769/oauth/callback` | `search:read`, `channels:read/history`, `groups:read/history`, `im:read/history`, `mpim:read/history` | User `chat:write` for exact reviewed posts/replies |
| Dropbox | Public app using PKCE, with the chosen content access scope. `http://127.0.0.1:8769/oauth/callback` | `account_info.read`, `files.metadata.read`, `files.content.read`; request offline access | `files.content.write` for reviewed text writes |
| Microsoft | Public/native client authorization-code flow with PKCE, delegated Graph permissions. `http://localhost:8769/oauth/callback` | `offline_access`, `User.Read`, `Mail.Read`, `Calendars.Read`, `Files.Read` | `Mail.Send`, `Calendars.ReadWrite` |
| Notion | Registered public integration using its own confidential OAuth client, selected pages and integration capabilities. `http://127.0.0.1:8769/oauth/callback` | Configure Read content in the integration and authorize selected pages | Configure Insert content for reviewed paragraph appends |

Use the provider's current registration rules if its console requires a different
loopback host/port or additional app review. APRIL validates the registered
configuration and uses only fixed provider authorization/token endpoints; it
does not accept a model-specified issuer or callback. Unsupported registrations
must be corrected in the provider console rather than bypassed in APRIL.

For Microsoft, `tenant` can be `common`, `organizations`, `consumers`, or a tenant
UUID. Organization policies may require an administrator. For Notion, keep the
client-secret file private and outside source control. Public-client providers
reject a supplied `client_secret` rather than treating a desktop installation as
a confidential server.

### Example public-client configuration

```json
{
  "provider": "microsoft",
  "client_id": "YOUR_REGISTERED_CLIENT_ID",
  "tenant": "common",
  "callback_port": 8769
}
```

Select **Enable separately reviewed actions** during sign-in to request the
additional permissions. A write-capable connection still needs explicit turn
selection, an exact fixed proposal and a one-use native action review. Connecting
with a manual token never enables these new write operations.

## Renewal and reconnecting

When the provider issues an expiring access token and a refresh token, APRIL
renews it before use. Refresh is account/provider scoped and rotation is saved
atomically. An uncertain exchange is not replayed; reconnect if the status says a
renewal may be incomplete. A disconnect or a newly connected provider account
cannot be overwritten by an older refresh completing later.

**Connection status** shows the stored authentication method, expiry and refresh
availability, without credentials. It is not a live permission test. Providers
can revoke access or change requirements between operations. Manual tokens have
no renewal flow and need replacement when expired.

## Existing Google connections

Google still uses a native-selected Google Cloud Desktop OAuth client JSON.
Enable Gmail, Drive, Docs, Sheets and/or Calendar APIs appropriate to the selected
connector. Reconnect to grant newly needed scopes:

- Gmail reviewed writes add compose and modify alongside send.
- Drive reviewed writes add Docs and Sheets scopes alongside `drive.file`.
- Calendar reviewed writes use `calendar.events` for selected events/calendars.

Reads remain per-turn selected. Revision/etag/value-hash checks protect against
stale edits where the provider supports them; the Sheets and Notion action
receipts explicitly state their preflight-only concurrency limit.

## Official references

- [Slack public-client PKCE](https://docs.slack.dev/authentication/using-pkce/)
- [Dropbox OAuth guide](https://developers.dropbox.com/oauth-guide)
- [Microsoft authorization-code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow)
- [Notion authorization](https://developers.notion.com/guides/authorization/overview)
- [Google Docs revision-aware updates](https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/batchUpdate)
- [Microsoft file-content downloads](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0)

## Linear and ClickUp (personal read-only connections)

Choose Connections or Setup → Linear / ClickUp. Enter a personal key in the native secure field, never in chat. Linear supports title-substring search, selected issue reads and paged teams; ClickUp supports workspace discovery, paged task metadata and selected task reads. Use a read-only Linear key restricted to the needed teams; ClickUp personal keys inherit account permissions but APRIL exposes no writes. Linear also participates in the selected-app unified search. ClickUp has no global text-search adapter: select a workspace and inspect pages instead. Keys are manually replaced on expiry or revocation. No OAuth registration or webhook is provisioned. See [Linear API](https://linear.app/developers/graphql), [ClickUp authentication](https://developer.clickup.com/docs/authentication), [ClickUp workspace tasks](https://developer.clickup.com/reference/getfilteredteamtasks).
