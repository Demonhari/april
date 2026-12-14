# Optional text sharing host

This is a standalone, single-owner web application for publishing a reviewed text copy. It has no APRIL database, Keychain, model, mail, browser or tool access. The owner can publish a text copy from the browser. A Mac user with an invitation can load a draft or separately approve a revision update in Space. One-time exchange uses an invitation once. A [live Space session](../../docs/SITE_AND_SPACE_UPGRADE.md#work-together-in-the-space-editor) keeps the invitation in native memory for up to 15 minutes. Each Mac publication requires its own confirmation.

## Sharing permissions

For account-only sharing, first configure `APRIL_TEAM_ACCOUNTS` on this host. Generate a separate high-entropy code per person in a private terminal with `python3 -c 'import secrets,hashlib; key=secrets.token_urlsafe(32); print(key,hashlib.sha256(key.encode()).hexdigest())'`. Give the first value only to the account holder. Use the second value in the host setting, for example `{"alex":{"sha256":"<64 lowercase hex characters>","projects":{}}}`. Preserve existing accounts and project memberships. Restart the service after changing its environment. Never reassign account names while invitations are active.

Select **Require a named team account** when creating the copy. Under **Sharing permissions** invite the exact account name and select a role. Each request requires both the invitation and a current team key for the named person. The host issues no general reading or editing link for these copies. The [site and Space guide](../../docs/SITE_AND_SPACE_UPGRADE.md) explains how to review an @APRIL suggestion.

For ordinary sharing, open **Manage existing links** and expand **Sharing permissions** for the document. Create a unique label and a view, comment or edit link. Record the link when shown. The host stores a token hash. Anyone holding the link inherits its role, so use labels that are safe to show in the discussion. A label is not proof of identity. **Remove** revokes one invitation. Revoking the copy invalidates all links and deletes associated discussions.

Up to 50 named invitations can exist on one active document. Named commenters and editors can submit notes on the current version. Named viewers and holders of the original edit link can read the discussion. Notes are limited to 1,000 characters and 200 per document. The latest 50 appear in the interface. Earlier comments remain attributed to their original labels after link removal.

Workbook and presentation JSON can expose up to 250 supported fields. The full text remains available. Structured edits share the same revision and conflict handling as text. Inspect the saved content before bringing it back to Space. Only valid content without embedded images can be exchanged with the desktop editor.

## Before using real content

- Use a dedicated HTTPS origin. Disable request body, authorization header, `X-April-Account` header and browser telemetry capture at the proxy. Configure rate limits and a 500,000-byte maximum body. The app serves its own HTML, CSS and JavaScript. Rebuild the image regularly and review pinned dependencies for updates. Keep the browser and reverse proxy on one origin.
- Set a random, unique `APRIL_PUBLISH_KEY` of at least 32 characters through the hosting provider's secret configuration. A 32-byte URL-safe random value works. Do not reuse a provider token or put a secret in a URL. Anyone with the publisher key can create, list and revoke shared copies.
- Use one application instance with a private persistent disk writable by UID 10001. Set `APRIL_SHARE_DB` to an absolute path on this volume. The container default is `/data/shared.sqlite3`. The database stores the title and text in plaintext. Select a hosting, disk encryption and backup policy suitable for the data. Anyone with access to the service or disk may be able to read the material.
- Treat viewer and editor links as credentials. URLs contain high-entropy tokens in the fragment. The page clears that fragment after loading and uses the token for same-origin requests. The database stores token digests. Ordinary link holders can read or copy the text. An editor can also replace the shared body. A full audit trail is outside this service.

## Run an isolated smoke check

Build from the repository root. The following example binds to loopback, uses a temporary in-memory filesystem and expects `APRIL_PUBLISH_KEY` to be set in your shell. It discards test data when the container exits.

```sh
docker build -f deploy/sharing/Dockerfile -t april-sharing .
docker run --rm -p 127.0.0.1:8770:8770 --tmpfs /data:uid=10001,mode=0700 \
  --env APRIL_PUBLISH_KEY april-sharing
```

Open [the local sharing page](http://127.0.0.1:8770/) on the same machine. Publish a harmless sample, then open the viewer and editor links in separate tabs. Keep the original links because a page refresh clears the session. Change one copy, check that the other refreshes, and try saving from two editors. A stale editor must compare and reconcile the newer revision. Revoke the sample and check both links again. The `/healthz` endpoint checks configuration and whether SQLite can open a transaction.

For optional Render hosting, inspect [render.yaml](render.yaml). The blueprint references the Dockerfile from the repository root and requests one **paid** service with persistent storage. Review costs, network controls, the generated secret, disk permissions and readiness before using it. Creating or pushing these files does not provision a service.

## Limits and housekeeping

- Up to 100 active copies. A single title is limited to 180 characters. A body holds up to 120,000 characters subject to the encoded request limit. Links last from one hour to 30 days.
- Only the latest saved body is kept. Download an independent copy if you need earlier revisions. Visible viewers and live editors check about once a second. Manual editors check about every five seconds.
- Each editing tab can opt into **Share my edits as I type**. After a short typing pause the browser sends a changed span, its base revision and random identifiers for the tab and request. An active count represents recently seen tabs, capped at 64, and expires after 12 seconds without a heartbeat. It conveys no identity.
- The server keeps offsets and lengths for up to 100 live revisions. It merges nonoverlapping spans in arrival order. Repeated requests, overlaps, stale history and intervening full saves require comparison. A manual save resets merge history. Conflict and network errors pause live edits. Download your draft before leaving a tab with unsaved changes.
- Run two editor tabs against a sample copy and enable live editing in each. Confirm a new sentence reaches the second tab, then change it there. Test a conflicting manual edit and check both versions are available for review. A Mac Space session can follow a workbook or presentation as a live draft. Local saving remains explicit.
- Revoking a copy deletes its active row and invalidates both tokens. Expired copies are refused and cleared during subsequent data requests. Removing rows does not securely erase disk blocks, backups or previously downloaded content.
- Rotating the publisher key does not invalidate individual links. Revoke the affected entries under **Manage existing links** when needed. An owner who loses a URL must revoke and republish the text.
