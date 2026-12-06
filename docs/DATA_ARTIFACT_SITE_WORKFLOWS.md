# Data, artifact review and website release workflows

APRIL 2.6 adds local dataset joins, exact-export inspection and a source-bound
static website release workflow. These features use the existing account scope,
native selectors, coding sandbox and separately reviewed provider actions.

## Analyze more than one dataset

Open CSV, TSV or a selected XLSX worksheet in **Data analysis**. The existing
limits remain: three snapshots, at most 32 MiB each and 64 MiB combined; each
snapshot has at most 100,000 scanned data rows, 100 columns and one million cells.
XLSX formulas use the file's saved caches when imported; APRIL does not calculate
the workbook. Snapshot bytes stay immutable after opening.

**Data quality and keys** reports missing values, exact distinct values,
duplicates, mixed numeric/text columns, surrounding whitespace and whether each
column is a complete unique key in the selected rows. Duplicate-row counts apply
to the selected columns. It does not silently clean values. **Browse rows** can
sort text or finite numbers. Missing and invalid numeric values remain last in
either direction, and ties preserve input order. Sorting happens before paging.

**Join two open datasets** supports inner, left and full joins. Choose the two
keys and the expected relationship. The default many-left-to-one-right
relationship rejects duplicate right keys. Many-to-many joins require an
explicit selection; their predicted output is checked before materialization.
An identifier such as `001` remains different from `1`. Matching is case and
whitespace sensitive; a blank key component never matches another blank.

Joined columns have `left.` and `right.` prefixes. A nested analysis runs over
every joined row, with filters and page cursors applied by the normal analysis
engine. Results include both source hashes, matched-pair counts, unmatched row
counts and duplicate-key counts. The derived snapshot remains in memory and does
not replace either source. Joins allow at most 100,000 rows, 100 columns, one
million cells and 64 MiB of expanded text. The model can also use up to three
paired key columns through the fixed `datasets.join` schema:

```json
{
  "left_on": ["customer_id"],
  "right_on": ["id"],
  "how": "left",
  "relationship": "many_to_one",
  "query": {
    "operation": "aggregate",
    "columns": ["left.amount"],
    "group_by": ["right.region"],
    "limit": 100
  }
}
```

Both opaque snapshot IDs must be selected for the model's current turn. Neither
the tool nor the UI accepts SQL, Python or arbitrary filesystem paths. JSON
exports recalculate the selected query, use a native save dialog and recheck
account/selection scope. An exported rows page contains that page, with its next
cursor and total coverage; it does not imply that every raw joined row was
exported.

## Inspect the actual exported artifact

**Review full file** now inspects the same immutable bytes that will be saved:

| Format | Native inspection |
| --- | --- |
| XLSX | Worksheet names/order, row and column dimensions, text/formula types, numeric preservation, editable chart count, formula and large-integer diagnostics |
| PPTX | Slide count, requested visible text, selected images, editable tables/charts, speaker notes and exported object bounds |
| DOCX | Requested paragraph text, table dimensions and selected images |
| PDF | Readable bounded pages, text-extraction counts, page sizes and replacement-glyph indicators |

Office packages must not contain external resource relationships. Office-to-PDF
review additionally inspects the actual rendered PDF and checks that a
presentation has one rendered page per slide. Inspection failures prevent a
review from being accepted; they do not generate a success claim. Text presence,
editable objects and formula preservation are distinct from visual correctness,
recalculated values and font availability.

The review displays its inspection checks and native inventory. Layout
heuristics also flag text hidden by later opaque shapes, dense Unicode text,
heading/page-break issues and worksheet printing/type concerns. Document and
worksheet findings identify their source location without claiming to know an
exact rendered page.

**Add check as comment** creates an editable review comment only on a page that
has actually been rendered. For a finding without an exact page mapping, the
owner selects the relevant rendered page first. It neither changes the file nor
sends a message. Existing limits of twelve comments across three pages, exact
export hashes, expiring account/chat scope and explicit feedback submission
remain in force.

## Build and publish a static website

In **Coding workspace → Website build and publication**:

1. Run the project's actual build and verification in the existing restricted
   coding runtime. Use the separate reviewed setup workflow for dependencies
   that need network access.
2. Enter the GitHub repository/base branch in the publication fields and the
   intended hosting build command. Choose the finished static output directory
   through the native picker. It must be within the selected repository and
   contain a nonempty `index.html`.
3. Inspect the captured file list, hashes, source digest and configuration.
   Save the handoff ZIP through the native save dialog.
4. Publish the reviewed source through the normal GitHub review-branch flow and
   check CI for its exact published commit.
5. For an existing Render Static Site, enter its service ID, prepare the exact
   deployment review, inspect the payload and approve through the native dialog.
   Then use **Check deployment now**. A successful deployment is reported only
   when the provider reports `live` for the requested commit.

The static snapshot supports up to 2,000 ordinary asset files, 8 MiB per file and
64 MiB total. It rejects symbolic links, protected/credential paths, server code
and special files. No website JavaScript runs inside the APRIL WebView. The ZIP
contains `site/`, a per-file manifest, setup instructions and an optional
`render.yaml` with automatic deployment disabled. The configuration is inert
until the owner submits it to Render. A newly created service can still trigger
its initial deployment during provider setup.

New service creation, workspace selection, public visibility and any provider
charges remain explicit setup in the owner's Render account. Existing-service
deployment requires a matching repository, active static-site type, root build
directory, build command, publish path and branch. The exact source publication
must have no pending/failed acceptance checks. GitHub's reported checks for its
exact commit are read live during preparation and again after native confirmation;
a saved CI receipt never authorizes deployment. Both GitHub and Render connection
identities remain bound to the review. Failed, pending, missing, incomplete or
unavailable CI blocks deployment, as does a changed connection. The final fresh
CI result must be complete, match the publication and be no older than sixty
seconds; it is recorded with the deployment receipt.

Service configuration, source and build bytes are also checked again after
native confirmation. These reads do not atomically lock either GitHub CI or
Render configuration with the deployment request, so a later concurrent provider
change can still race the final read. The review discloses this limitation. The
reported checks do not independently establish required branch rules or full
test coverage.

Source and output are captured alongside each other. This alone does not prove
that the output was generated from that source; the UI preserves actual command
evidence instead of inventing build provenance. Render rebuilds the published
commit and does not receive the local output ZIP. Neither a local archive hash
nor a started deployment is evidence that a website is live. Provider outcomes
and the requested commit remain visible separately, and the owner can open the
verified live URL for a behavior check.

Website handoffs expire after fifteen minutes and bind to the account and
selected folder. Source or build edits invalidate export/deployment preparation.
Deployment approvals are single use. Unknown provider outcomes become uncertain
ledger receipts without automatic retry. The normal Activity view retains the
provider receipt; the dedicated status button tracks deployments started during
the current workspace session.

## Implementation and verification

The implementation lives in `dataset_analysis.py`, `dataset_join.py`,
`experience_capabilities.py`, `artifact_export_audit.py`, `artifact_quality.py`,
`artifact_design.py`, `website_release.py` and the existing coding lifecycle
mixin. Their existing trusted UI modules provide all owner-facing controls;
`native_bridge.py` explicitly allowlists the new operations.

Focused offline tests exercise joins, duplicate amplification, missing keys,
sorting, export types and structure, source/output drift, native-dialog account
switches, fixed provider endpoints, single-use deployment reviews, uncertain
receipts and exact-commit status. Browser tests cover late join/handoff results,
safe text rendering, separate deployment approval and rendered-page comments.
They use the existing required browser gate in CI. Offline tests do not claim a
live macOS picker, provider account, hosting deployment or browser verification.

Provider schema references, checked during implementation:

- [Render service retrieval](https://api-docs.render.com/reference/retrieve-service)
- [Render Blueprint specification](https://render.com/docs/blueprint-spec)
