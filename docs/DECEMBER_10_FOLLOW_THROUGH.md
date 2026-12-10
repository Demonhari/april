# December 10 follow-through: connected project work

This source batch builds on the previous integrated update. It does not change
APRIL's desktop-only identity, provision cloud infrastructure, or introduce
unreviewed external writes.

## New workflows

- **Connections → Linear / ClickUp**: connect a separately authorized personal
  API key through native Keychain setup. Linear supports viewer, paged teams,
  title-substring issue search and selected issue detail; ClickUp supports
  viewer, workspace selection, bounded task pages and selected task detail.
  Linear participates in existing selected-app unified search. ClickUp requires
  an explicitly chosen workspace, not an assumed global full-text search.
  Fixed read endpoints, authorization boundaries, no redirects and bounded
  projections are enforced. No mutation or new OAuth registration is added.
- **Memory → Approved memory overview**: show up to 60 current approved
  records grouped by scope, with pinned entries first, separate pending and
  expired counts, source type and expiry. New whole-message English work-role
  and work-goal patterns create review suggestions only, never automatic
  approvals. This is a local record overview, not a synthesized profile or a
  new provider of model context.
- **Responsibilities → Prepare follow-ups automatically**: native confirmation
  enables a revision-bound, local policy. At the saved review interval, changed
  linked evidence can produce one ordinary queued Work item. An unresolved
  previous action blocks new preparations. Edits, review, or pause invalidate
  the opt-in. There is no automatic model call, external action, or permission
  grant. Start the prepared Work item explicitly. The local check requires
  APRIL to be open and is not a cloud personal agent.
- **Hosted read-only work → Check service → Prepare reply draft**: refresh the
  verified email receipt and enabled route, validate its sender/recipient and
  completed email job, then show the bounded result as an editable unsent
  draft. Copying the draft is a separate explicit clipboard action. It does
  not send email, execute retrieved instructions, infer a reply thread ID, or
  grant outbound mail access. The independently provisioned worker remains
  read-only.

## Verification

The added offline tests cover provider request boundaries, memory review,
local queue consent/revision/deduplication, and reply draft checks. See CI at
the exact commit for test and build results. Live provider and Mac acceptance
require the owner's configured services and device.

## Remaining implementation and infrastructure work

Broader connector coverage and reviewed provider actions, model-assisted
background memory consolidation, hosted browser/coding and collaboration,
continuous hosted agents and two-way email, richer voice and media workflows,
Office fidelity, public plugin distribution/moderation, live map/booking
providers, specialized domain integrations, and empirical model-quality and
latency comparisons are not completed by this batch. Hosting, credential
issuance, provider subscriptions, service policies and live permissions require
separate owner setup. Do not treat the code or offline tests as evidence of
live-service parity.
