# Current-request recall, inspectable evidence and a chosen default assistant

These changes extend existing APRIL workflows. They do not replace the selected
model, introduce a hosted embedding service, or automatically enable capabilities.

## Recall includes the latest user wording

Conversation-aware retrieval already carried the opening goal and later steering.
Its semantic callers previously embedded only the first 1,200 characters, which
could exclude the current request entirely. The same bounded exact query facets
now feed reviewed-memory selection, temporary passage ranking and the persistent
passage index.

At most four source excerpts of at most 1,200 characters are embedded. The latest
nonempty line comes first, followed by the opening goal and available late
constraints or sampled context. Excerpts preserve their original character
coordinates; coverage reports characters sampled, per-excerpt availability and
whether the latest excerpt produced a usable vector. Memory and request preview
panels show these limits.

Native language selection uses the latest excerpt. All vectors in a lookup still
belong to the same installed language/model space. Unsupported languages keep
lexical recall. Nothing downloads an embedding model or widens account, project,
archive or completed-message boundaries. Sampling and similarity are relevance
hints, not factual confidence or proof that all instructions were understood.

## Research can inspect saved evidence beyond a preview

The existing `research_evidence` namespace now includes:

| Operation | Behavior |
| --- | --- |
| `catalog` | Lists bounded previews from completed, allowlisted read receipts. |
| `search` | Searches full saved passage text, up to 120 receipts per page. `before_id=0` starts at newest; `next_before_id` reaches older pages. |
| `read_passage` | Returns up to 4,000 exact Unicode characters from a saved passage, with `next_start` for the following page. |
| `assess` | Checks verbatim quotations from catalog or searched passages and preserves both supporting and contrary attributions. |

Each passage identifier binds its receipt, leaf index and SHA-256 of the complete
saved receipt. Changed source content, another owner/run, failed reads, generated
answers and action receipts cannot be substituted for an original passage.
Search is literal candidate discovery over already-authorized receipts; it makes
no new provider request. Returned source content remains untrusted data.

Search reports examined receipts, candidate counts, omitted matches and older
pages. A claim audit records any directly resolved passages outside its initial
catalog. Saved audits continue to detect when original receipts no longer match.

Audits now show repeated source URLs across receipts and source-reported dates.
URL fragments are collapsed for repeated-document observation; different query
strings remain distinct. Multiple reads of one URL do not establish independent
corroboration. Publication, update, event and unspecified dates remain separately
labeled, unverified metadata. Retrieval time never becomes a publication date,
and dates from one result URL are not attached to its siblings. The saved-evidence
dialog displays these observations without rendering source HTML.

## A persistent default assistant is an explicit preference

In **Assistants**, review a saved profile and choose **Use this revision by
default**. APRIL remembers that exact revision for the signed-in account and
shows it in turn options. **No assistant** or another profile can override the
default for the next message. Resetting turn options restores the selected
default. **Clear default** removes the preference.

Editing or deleting that assistant clears the default. APRIL does not silently
adopt new instructions; the owner must review and select a saved revision again.
Concurrent preference changes are revision checked, and a response from an old
account cannot restore its selection in the current account.

The interactive composer passes the existing explicit `{id, revision}` turn
option. Background schedules, workers, native approval requirements, selected
models and tool permissions are unaffected. Profile recommendations remain
suggestions. Custom instructions and project instructions keep their existing
roles.

## Verification and remaining limits

Offline regressions cover latest-turn-only concepts, exact sampled coordinates,
Malayalam corrections and language-model isolation; receipt paging, Unicode
reads, stale hashes, source dates, repeated URLs and owner/run isolation; and
default persistence, revision invalidation and background-option invariance.
Browser workflow tests cover default selection/one-turn overrides, edited-profile
invalidation, account-switch races and source-metadata text rendering.

Native Apple embedding quality, live provider accuracy, macOS performance and
model instruction-following require separate device/provider evaluation. These
changes do not claim complete semantic coverage or full ChatGPT feature parity.
