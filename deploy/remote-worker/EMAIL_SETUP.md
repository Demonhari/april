# Optional inbound email tasks

Worker 1.2 accepts actual received mail through **Amazon SES receipt rules → an
Amazon SNS topic → the worker's HTTPS endpoint**. A verified message queues the
server operator's fixed read-only task. Results appear in APRIL's remote jobs
panel and can be imported using the existing result collector. Outbound replies require the optional, separately configured owner-only sender below.

This is an executable integration, not a provisioned mailbox. It requires your
own AWS account, a domain you control, a supported SES receiving region, DNS,
an HTTPS worker with persistent storage, and separately authorized server model
credentials. The application does not create resources or copy Mac credentials.

## Optional address provisioning

This path creates a unique address and can provision a dedicated topic, subscription and receipt rule. You need an existing SES receiving domain with DNS, an active receipt rule set, a public HTTPS worker and a separately authorized AWS operator. AWS charges can apply. Use a private terminal on a trusted machine with the worker dependencies, a recent boto3, and a mode-600 worker configuration. Keep the plan outside the repository.

1. Run the offline step below. Use the exact owner namespace, receiving domain, allowed sender, HTTPS origin, region, AWS account ID and active rule set. Inspect the generated address and job. Copy only the plan's `route` object into the `email_routes` array and restart the worker. Check service health.
2. Run the subscribe step. Check the account, topic, delivery endpoint and scope before approving. The helper creates a new topic restricted to the intended SES rule with signature version 2. It requests an HTTPS subscription. Use the **subscription confirmation** command under Configure SES and SNS below before continuing.
3. Run the activate step. Confirm the exact address, topic and existing rule set. The helper checks for one confirmed subscription and adds a matching TLS-required receipt rule with scanning enabled. It leaves the active rule set selection and DNS unchanged. Test delivery from the allowed address. Owner-only replies require the separate SMTP process below.

```sh
python scripts/setup_inbox.py prepare "$APRIL_REMOTE_CONFIG" "$HOME/april-inbox.json"
python scripts/setup_inbox.py subscribe "$APRIL_REMOTE_CONFIG" "$HOME/april-inbox.json"
# Confirm the signed SNS subscription on the worker before activation.
python scripts/setup_inbox.py activate "$APRIL_REMOTE_CONFIG" "$HOME/april-inbox.json"
```

A private attempt marker is written before each AWS change. If a request times out or fails, inspect the resources and marker first. The helper does not automatically repeat or undo provisioning. For manual setup, start below.

## Configure the route

1. Follow [the worker setup guide](../../REMOTE_WORKER.md). Keep one worker
   process per SQLite database. Back up that database: it contains both jobs and
   the delivery records that prevent duplicate work.
2. Copy the object from [email-route.example.json](email-route.example.json)
   into the private worker configuration's `email_routes` array. Replace every
   placeholder. Use the exact existing owner namespace, SNS topic ARN, one
   recipient address, and a short list of sender addresses. A recipient can
   map to only one account/task. Set `enabled` to `true` when ready.
3. Choose the fixed job's allowed model, instructions, provider list and web
   permission. These fields must already be allowed by the associated worker
   account. The incoming email cannot replace them. The example selects no
   providers and no web search. Keep fixed instructions within 4,000 characters;
   remaining input space is reserved for bounded email source data.
4. The optional `min_interval_seconds` is 60–86,400 seconds (default 300).
   Repeated deliveries return their existing receipt. New messages inside that
   interval receive HTTP 429 so SNS can retry; they are not silently dropped.
5. Restart the worker after updating its private configuration. In APRIL,
   reconnect once to discover version 1.2's inbox and health controls. Choose
   **Check service** to inspect this account's configured routes and receipts.

## Configure SES and SNS

Use the AWS console or your own explicitly authorized infrastructure workflow.
The optional provisioning helper above performs these changes only during its explicitly approved stages.

1. Verify the receiving domain in SES and configure the region's receiving MX
   record. Choose a region that supports SES email receiving and an SNS topic
   in the same region. Do not point the whole domain at this service unless
   that is your intended mail routing.
2. Create a dedicated **standard SNS topic** for APRIL. Set its
   `SignatureVersion` attribute to `2`. Restrict its publishing policy to SES
   from the intended AWS account/receipt-rule source; do not allow public
   publishing. The worker accepts only the exact configured account/region/
   topic ARN and verifies every signed envelope.
3. Add an HTTPS subscription whose endpoint is
   `https://YOUR_WORKER_HOST/v1/email/research-inbox` (replace the final path
   component with your configured route ID). Keep **raw message delivery off**:
   APRIL verifies the SNS signature envelope.
4. SNS sends a signed `SubscriptionConfirmation`. APRIL validates it and stores
   its token in the private worker database. It does not follow the supplied
   URL, confirm automatically, return the token to the browser, or write it to
   logs. The panel shows “Awaiting the server operator's SNS subscription
   confirmation.” On the server, explicitly run:

   ```bash
   APRIL_REMOTE_CONFIG=/your/private/worker-config.json \
   .worker-venv/bin/python remote_email.py --confirm-subscriptions \
     --database /your/private/worker-data/jobs.sqlite3
   ```

   The existing `APRIL_REMOTE_CONFIG_JSON` secret setting works as well. In a
   container, run the same command inside the running worker with
   `--database /data/jobs.sqlite3`. This command confirms only previously
   verified tokens for currently configured enabled routes, using a fixed
   `sns.<configured-region>.amazonaws.com` HTTPS endpoint. It never follows a
   webhook-provided URL or starts jobs. Run it promptly after SNS sends the
   confirmation; request a new confirmation if the provider token has expired.
5. Create and activate an SES receipt rule matching **only the configured
   recipient**. Enable spam/virus scanning. Add an SNS action pointing at that
   topic, with content encoding **UTF-8**. Use the receiving SNS action that
   includes raw email content; an S3-only receipt, event publishing notification,
   bounce notification, or URL to a message is not an inbox payload.
6. Send a small test email from the allowlisted mailbox whose domain passes
   aligned authentication. Open **Check service**, confirm its receipt, then
   **Refresh** jobs and inspect/import the result. Verify a disallowed sender
   does not produce a job. These are live deployment checks for your environment;
   the repository's tests use local certificates and fake inference only.

The reverse proxy must permit POST bodies of at least **384,000 bytes** on this
single endpoint. Normal worker JSON endpoints keep their smaller 32,000-byte
limit. Apply request/concurrency limits at the proxy and retain the worker's
default ten-second socket timeout. Do not log request bodies or authorization
headers. Outbound requests for signature verification are restricted to the
configured region's SNS signing-certificate host, require TLS and do not follow
redirects or environment-configured proxies.

## What counts as an authorized message

The worker requires an SNS v2 RSA/SHA-256 signature from a certificate retrieved
over HTTPS at the expected regional SNS host. The exact topic ARN must match
the route. Notification time must be within the past 24 hours (with five minutes
of future clock tolerance); keep the server clock synchronized. Deliveries
retried for longer than that window need operator investigation and a new
message, not automatic replay of old uncertain work.

Inside the signed SES receipt, `spamVerdict`, `virusVerdict`, and `dmarcVerdict`
must all be `PASS`; either DKIM or SPF must also pass. The single matched SMTP
envelope recipient must equal the configured inbox, and exactly one MIME From
address must equal both SES's parsed From and a configured sender. Addresses
are compared case-insensitively. DMARC authenticates an aligned domain: it is
not proof of the identity of a person using that mailbox. Only allow sender
domains/mailboxes you trust for this fixed read-only scope. Forwarding systems
that break DMARC will be rejected; send directly or use a properly authenticated
forwarding setup. An email header alone never grants access.

Email body and attachment text are appended as clearly marked untrusted JSON
source material under the operator's original task. No email command can enable
extra providers, change the model, add write tools, change credentials, pick a
remote URL, execute a shell command, or create an outbound reply.

## Optional document and image analysis

Leave `attachment_analysis` false for text-only delivery. When explicitly true
on a trusted route, PDF, DOCX, XLSX and PPTX with matching filenames and MIME
types can contribute embedded text within the existing shared excerpt budget.
The parser does not run macros. Invalid or unreadable input gets an omission
receipt. The operator should enable this only when the configured model and
data policy allow the selected material.

Up to two PNG, JPEG, WebP or GIF attachments can also supply first-frame JPEG
vision inputs with metadata stripped. The combined data URLs are capped at
512,000 characters. The worker stores these copies in the job database during
queueing and execution. Leaving queued/running state removes the image rows.
They are excluded from job details, evidence records and later manual resumes.
This is a logical deletion. Treat database files, backups, input text and
model results as sensitive. Review the job output before sharing it.

## Attachment and retention limits

| Input | Enforced treatment |
| --- | --- |
| Raw MIME message | At most 150,000 UTF-8 bytes |
| MIME structure | At most 32 parts; nested `message/rfc822` attachments rejected |
| Attachments | At most 5, each at most 64,000 decoded bytes |
| Plain body | At most 6,000 characters included, with truncation disclosed |
| HTML body | Text extraction only; scripts, styles, remote images and URLs are not executed/fetched |
| Text/Markdown/CSV/JSON attachments | At most 2,500 text characters total, with truncation disclosed |
| Other attachments | Metadata and SHA-256 by default. The optional policy above permits supported documents and images. Archives remain excluded. |
| Model text input | At most 16,000 characters, including fixed instructions and source JSON |
| Durable delivery records | At most 10,000 per owner; operator review required at the limit |

The inbox is intended for short task material. Larger files can be reviewed
through APRIL's separately selected local or connected document workflow; the
mail service does not silently fetch attachments from a link.

A delivery receipt and its job are committed in one SQLite transaction.
Duplicate SNS IDs and duplicate SES message IDs cannot enqueue another run;
reusing an ID with different content is rejected. This remains true across
concurrent requests, process restarts and removal of the result. Removing a job
also clears its sender/recipient/subject and attachment metadata from the inbox
receipt. Minimal delivery identifiers and content hashes remain to prevent
duplicate execution; keep that database when redeploying.

If a configured server credential is expired, a verified email still receives a
durable job receipt. The worker marks the run failed before using the credential.
After the operator renews server authorization, **Review and continue** starts a
separate, reviewed run. Neither a token update nor an email redelivery silently
restarts an incomplete job.

## Optional owner-only replies

Leave `owner_replies` false for an ordinary read-only inbox. To enable replies on a dedicated verified route, use exactly one allowed sender (your personal mailbox), a different recipient (APRIL's inbound mailbox), `"providers": []`, `"web": false` and `"owner_replies": true`. Choose a fixed job prompt appropriate for personal questions. Enable the route after completing the SES/SNS setup above and restart the worker. Keep the public webhook behind HTTPS.

Run `.worker-venv/bin/python owner_replies.py` as a separate process on the same trusted host. Give only this sender access to the SMTP credential. Use a private service environment with these values.

| Variable | Value |
| --- | --- |
| `APRIL_REMOTE_DB` | Absolute path to the worker's jobs database |
| `APRIL_REPLY_NAMESPACE` | Exact owner namespace |
| `APRIL_REPLY_ROUTE` | Dedicated route ID |
| `APRIL_REPLY_OWNER` | Sole allowed personal sender |
| `APRIL_REPLY_ADDRESS` | APRIL inbound address, also authorized to send |
| `APRIL_SMTP_HOST` | SMTP hostname with TLS on port 465 |
| `APRIL_SMTP_USER`, `APRIL_SMTP_PASSWORD` | Dedicated SMTP credentials |

The sender checks for completed jobs from this route within 24 hours. It sends up to 32,000 characters only to the configured owner. It ignores inbound forwarding instructions, list mail and automatic replies. The incoming message must have a valid Message-ID. A follow-up referencing an accepted APRIL reply can include up to 2,000 characters of the prior answer as context.

Check the inbox receipt before repeating a request. Accepted means the SMTP server accepted the message. An uncertain attempt is never retried. Stop the sender before changing or disabling a route. Protect the database, which contains message identifiers and content. Never commit secrets or a populated configuration file.

## Primary provider documentation

- [SES receiving concepts](https://docs.aws.amazon.com/ses/latest/dg/receiving-email-concepts.html)
- [SES SNS receiving action and limits](https://docs.aws.amazon.com/ses/latest/dg/receiving-email-action-sns.html)
- [SES received-email notification contents](https://docs.aws.amazon.com/ses/latest/dg/receiving-email-notifications-contents.html)
- [SNS signature verification](https://docs.aws.amazon.com/sns/latest/dg/sns-verify-signature-of-message.html)
- [SNS canonical signing fields](https://docs.aws.amazon.com/sns/latest/dg/sns-verify-signature-of-message-verify-message-signature.html)
- [SNS HTTP notification envelope](https://docs.aws.amazon.com/sns/latest/dg/http-notification-json.html)
