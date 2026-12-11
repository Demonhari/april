# Personal context and follow-through

APRIL can draft a personal context profile from selected approved memories,
refresh that draft on a reviewed schedule, show the health of recurring
responsibility checks, and turn a completed email task into a separately
reviewed local email action. These are usable desktop workflows. An independently
hosted worker remains read-only and requires separate operator setup.

## Personal context profiles

Open **Memory → Personal context profiles**. Choose a project scope and two to
twenty current approved memories, then choose an available signed-in model.
**Review sources and draft profile** opens a native review of the selected
records before using ChatGPT plan allowance.

The initial draft uses the existing text-only inference path with those selected
records. It does not add other conversation history, other memories, connected
apps, web search, or execution tools. Source records are checked again before
and after obtaining the account token, while streaming, and at completion. A
source change stops the draft; partial output stays incomplete. Profile drafting
prompts are excluded from automatic memory extraction, so quoted source records
cannot become new automatically saved preferences.

The response is saved as a normal conversation in the selected project. Select
**Review profile** to inspect each statement and its exact supporting quotes.
The validator requires a supported `april-profile` JSON block, a valid section,
and quotes present in the selected source records. Exact quote matching proves
where the words came from; it does not prove that the proposed summary follows
from them. The owner must review the meaning.

**Approve with native confirmation** consumes a one-use review and shows the
exact profile and citations. Approval checks the source revisions and original
source messages, the captured assistant response, the current account, and the
previous approved profile revision before and after the dialog. The original
memories are preserved. A declined, stale, changed, or expired review cannot be
reused.

Only approved, enabled profiles can enter later chat context. Every source in
the profile must still be current; a changed, expired, superseded, or removed
source makes it inactive. An individual statement is included only when all of
its cited memories have already been selected as relevant within the current
project. Profile text uses the remaining memory context budget and cannot
expand the memory allowance. Profiles provide context, never permissions.

Use **Disable this profile** to stop using the approved summary. **Remove draft
entry** removes the review listing and retains its conversation. A removed draft
entry does not erase a separately approved profile; disable that profile
explicitly if it should no longer be used.

### Recurring draft refresh

The recurring refresh form records an explicit first time, model, and interval
of at least one hour. Native review authorizes future approved revisions of the
same selected memory IDs and project. It does not authorize newly discovered
memories. Missing, moved, expired, or no-longer-approved sources stop the
schedule. Changes during a run also stop that run.

Each refresh creates a new saved draft. It cannot approve or replace a profile.
Inspect drafts in **Personal context profiles** and pause or remove the refresh
in **Schedules**. Source mapping and schedule creation are one transaction;
failure cannot leave an unbound scheduled inference job.

These are local schedules. The Mac must be awake, connected, and signed in.
Running while the APRIL window is closed requires the existing separately
enabled background agent. Sleep is not a hosted execution service. Failed or
interrupted runs stay paused for review rather than being replayed.

### Bounds

One profile draft accepts at most 18,000 source-content characters. A response
may contain up to twenty statements, each at most 600 characters, with at most
six distinct supporting source quotes per statement. Statement text totals at
most 6,000 characters; the formatted statement-and-citation review is bounded
to 22,000 characters. Output stops at 40,000 characters or three minutes.
At most sixty saved draft entries are retained per account. A prepared approval
expires after five minutes. Approved profiles contribute at most 2,400
characters within the existing remaining memory budget.

## Ongoing responsibility checks

**Responsibilities → Schedule read-only check** already creates real recurring
research using the selected model, app read scopes, web setting, objective, and
linked saved work. Fresh linked evidence is read for each run. Changing the
objective, cadence, source identities, or responsibility state invalidates the
approved scope. Local evidence-only follow-up preparation remains a separate
feature: it queues work for review and does not run it automatically.

Responsibility cards now show each check's actual schedule state, model, selected
apps, web permission, next due time, scope validity, and last error. **Open check
result** opens the saved complete or partial conversation. **Pause read-only
check** pauses a queued check without a new grant. A currently running check
must finish or be stopped through the running task controls first.

**Review and resume check** requires native review of the exact saved task and
previous error. The selected model and apps must remain available, and the
objective and source identities must still match their approved scope. The
control binds the saved schedule state and rechecks it after the dialog. It
rejects a concurrent change or another active check for the same responsibility.
A resumed schedule starts a new bounded read-only run when due. It does not
replay a pending tool call, promote an incomplete result to completed history,
or authorize external writes.

## Reviewed email follow-through

In **Remote work → Worker health and task inbox**, inspect a completed verified
email receipt and choose **Prepare reply draft**. APRIL rechecks the completed
email job, configured route, recipient, allowed sender, account, and worker
connection. The result is editable text, and preparing it does not send mail.

When Gmail or Microsoft is connected locally with its separately enabled
reviewed write grant, the draft offers a connection selector and **Review exact
email action**. This refetches the verified receipt, checks the current worker
and local mail connection identities, and prepares the existing fixed
`send_mail` action. It binds the verified sender as the recipient and includes
the owner's edited body. A subject longer than the action limit is shortened
to 250 characters and disclosed in the exact preview.

Inspect the full recipient, subject, and body before **Approve and send email**.
The existing native reviewed-action path checks the account, stored and cached
write grants, connection identity, and immutable payload before and after
confirmation and token renewal. The action has a saved local conversation for
its receipt. A successful provider response records success; an unconfirmed
response records uncertainty and cannot reuse the consumed approval. Check the
mailbox and receipt before deciding whether to prepare another action.

This creates a new plain-text email without attachments. An inbound worker
receipt does not contain the selected provider's mailbox message and thread
identifiers, so APRIL does not invent provider thread linkage. Provider
acceptance does not verify delivery. Editing the body or changing the selected
connection clears the visible preview and requires another preparation.

The hosted worker receives no send grant, local mail token, or native credential.
Its email ingress can start only operator-configured read-only work. Hosting,
account namespaces, worker credentials, read-only provider credentials, inbound
mail routes and sender allowlists, and credential renewal remain explicit
operator responsibilities. Connecting APRIL does not provision any of them.

## Validation

Offline tests exercise real SQLite state and the desktop bridge with fake
inference and provider transports. They cover exact source and response
binding, native-dialog races, account changes, one-use approval, project and
memory-budget restrictions, expiry, atomic schedule creation, text-only profile
inference, midrun source changes, reviewed monitor recovery, email connection
changes, and uncertain email receipts.

The composed UI tests cover source revision selection, inert rendering of model
and email content, separate draft and approval actions, edited-preview
invalidation, account-change handling, explicit refresh scheduling, and monitor
resume controls. Run them with an installed offline Chromium browser:

```sh
PYTHONPATH=.:tests APRIL_REQUIRE_UI_BROWSER=1 python3 -m unittest \
  tests.test_memory_profile_ui tests.test_remote_email_action_ui \
  tests.test_responsibility_monitor_ui
```

No offline test verifies live ChatGPT plan entitlement, live mail delivery,
real macOS native dialogs, an operator's server provisioning, or always-on
service availability.
