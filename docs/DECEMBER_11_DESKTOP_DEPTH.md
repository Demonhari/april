# December 11 desktop depth and reliability

This update keeps APRIL desktop-first and preserves explicit permission review.
It addresses the missing bridge entries for automatic local follow-up preparation
and the unsent remote-email draft. The native bridge guard is unchanged.

- Linear now reads a selected issue's paged discussion using a fixed GraphQL
  document. ClickUp reads selected task comments with the documented paired
  pagination values, and filters one explicitly selected workspace task page.
  No global ClickUp search, write, webhook, OAuth registration or new credential
  privilege is implied. Comments are bounded untrusted text; no attachments or
  reactions are downloaded. Empty filtered pages retain their continuation.
- Named project-app hints recommend existing connections and rank selected reads
  without enabling tools.
- The memory overview uses existing source provenance, distinguishes edits and
  automatic preferences, and keeps expired records out of the current filters.
- Responsibilities explain when a prior unresolved action blocks automatic
  local preparation. This is not autonomous inference or unattended execution.
- Remote email reply drafts reject empty sanitized content and show omitted
  attachment counts. All requests remain reads and drafts remain unsent.
- Space previews LARGE, SMALL and PERCENTILE over bounded numeric ranges;
  formula validation and dependency limits still apply. Unsupported expressions
  remain explicit.

The new regression tests cover the above code paths with controlled fixtures.
Actual Mac acceptance and configured service checks remain separate. The
existing `./verify.sh` workflow is the release gate; no tests are disabled.

## Remaining boundaries

The changes do not provision hosted browser/Codex runtimes, distributed
always-on agents, outbound mail identities, collaboration or persistent
application hosting, booking/health/financial services, live map tiles or
public plugin distribution. No third-party credentials or server deployment
are assumed. Full Office fidelity, continuous multimedia and actual matched
ChatGPT response/latency evaluation remain unfinished. See PARITY_STATUS.md.
