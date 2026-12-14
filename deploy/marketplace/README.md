# Optional workflow marketplace

This independent website lets people search, inspect and download APRIL assistant templates, interactive panels and instruction packages. Filter by **Type** to browse assistants or panels across categories. A community submission stays in a private queue until a curator publishes it. Anyone with access to the site can read all published text. Publisher identity is unverified. No account, checkout, plugin execution or automatic desktop installation is involved.

## Operate a host

- Use one service instance with a dedicated HTTPS origin, rate limits on all endpoints, a 128 KiB request limit and a private persistent disk writable by UID 10001. Disable logging of credentials and bodies. Protect curator access at the proxy where possible. Public submissions can fill a queue, so restrict access to `/submit` as needed.
- Set `APRIL_CATALOG_DB` to an absolute path on the disk. The container uses `/data/marketplace.sqlite3`. Pending and published packages are stored in plaintext. Plan disk encryption, backups and retention accordingly.
- Set `APRIL_CATALOG_KEY` to a unique random secret of at least 32 characters through the host's secret configuration. Anyone with this key can review private submissions and change the public catalog. Never reuse your worker or sharing key. Enter the key only on your trusted host. Clear it after review.
- Build from the repository root. The optional [Render blueprint](render.yaml) requests a paid service and disk. Review costs, disk permissions, origin and proxy controls before provisioning. A Git push alone starts no service.

For a disposable smoke test with the key already set in the shell, run the following commands.

```sh
docker build -f deploy/marketplace/Dockerfile -t april-marketplace .
docker run --rm -p 127.0.0.1:8771:8771 --tmpfs /data:uid=10001,mode=0700 \
  --env APRIL_CATALOG_KEY april-marketplace
```

Visit [the local test site](http://127.0.0.1:8771/) directly. The Mac marketplace button accepts HTTPS origins only. Confirm `/healthz` succeeds, search for a bundled workflow and check the full catalog download at `/catalog.json`. Stopping the test container discards its temporary database.

## Submit and review

1. In APRIL choose **Capabilities → Manage plugin packages**. Choose [Share an assistant](../../docs/PLUGIN_PACKAGES.md#browse-and-share-assistants) or export an installed package with an original ID outside the `april.` namespace. Assistant knowledge is excluded by default when sharing a local profile. Every field in the resulting JSON can become public. Include only public text and supported provider IDs. By default the server rejects extension recommendations. To allow specific public MCP servers, set `APRIL_CATALOG_MCP_ENDPOINTS` to comma-separated exact HTTPS endpoint URLs. The service checks these URLs at submission, publication and catalog load.
2. On the site, choose **Submit a package**, choose a category, read the text and submit it. The server validates the same manifest schema used by the desktop. It rejects extra fields, duplicate keys, unapproved extension connections, reserved IDs and some credential patterns. Review the actual content for secrets, misleading instructions and inappropriate claims. Automated checks cannot identify every risk.
3. Open **Curator tools**. Enter the key, load the queue, inspect every field including knowledge notes, suggested tools and form labels, then approve or reject. Check that labels do not solicit credentials or misleading consent. Each decision is bound to an individual submission and its SHA-256 digest. Conflicting or expired reviews require a fresh load.
4. To update an existing ID, verify the author independently. Load an exported higher version into the submission form and choose **Queue the package above as an update** in the curator panel. Reload, review and approve it. A previously published version stays available during review. Withdrawing an entry reserves the package ID and last version to prevent takeover. To republish, queue a higher version.
5. Use the [Mac import guide](../../docs/HOSTED_WORKFLOWS.md) to test installation. Verify the reviewed instructions before selecting the skill in any chat. Withdrawal cannot recall copies.

The queue holds up to 50 submissions. Pending entries expire after seven days on a subsequent request. Public snapshots include the bundled workflows and fit the native limit of 50 packages and 512 KiB combined. A listing exceeding the budget stays pending. Decline it or make room first. The service does not perform remote fetches, execute packages or distribute API credentials.
