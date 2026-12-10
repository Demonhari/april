# Artifact editing, plugin catalogs and calculated routes

This update completes three concrete workflows: copying spreadsheet formulas with relative references, discovering packages from an explicitly loaded catalog and obtaining a provider-calculated route inside an APRIL response. It also broadens local spreadsheet previews. Every workflow uses the existing account, draft, native-review and revision boundaries.

## Spreadsheet editing and local previews

In **Space → Workbook → Copy and fill formulas**, choose an existing source rectangle and destination rectangle. The destination can repeat the source in exact rectangular multiples. Relative references translate from each original cell; absolute references, literal types and formats are preserved. Overlap uses the original source snapshot. Source and destination must fit the existing sheet, and an operation can affect at most 5,000 cells. The complete workbook and dependency graph are validated before the edited draft is returned. An invalid reference or a newly introduced cycle rejects the whole operation without changing the source. **Save revision** then records the reviewed draft under the existing expected-revision check.

The local formula evaluator adds these supported forms:

| Group | Added behavior |
| --- | --- |
| Modern lookup | Exact `XLOOKUP` and `XMATCH`, forward or reverse search, typed matching, literal wildcard characters in exact mode and a lazy missing-value fallback |
| Text | Range-aware `CONCAT` and `TEXTJOIN`, case-sensitive `EXACT` and `FIND`, literal `SUBSTITUTE` and positional `REPLACE` |
| Types and blanks | `ISBLANK`, `ISNUMBER`, `ISTEXT`, `ISLOGICAL`, `COUNTBLANK`, with empty text distinct from a blank cell for `ISBLANK` |
| Dates | Numeric 1900-system `DATE`, `YEAR`, `MONTH`, `DAY`, `EOMONTH`, `WEEKDAY` and `DAYS`, including month/day overflow and Excel's historical serial 60 |

These calculations are read-only previews. Original expressions remain in saved/exported workbooks. Unsupported lookup modes, array results, locale-dependent date strings, missing dependencies and exhausted resource budgets remain explicit unavailable results. They cannot be hidden by `IFERROR`. The evaluator is not a complete spreadsheet engine, and this update does not claim Office rendering parity or collaborative document editing. Existing structured pages, editable slide shapes, revision history and export inspection remain available; see [artifact_editor_updates.md](artifact_editor_updates.md).

Microsoft's primary references describe [XLOOKUP](https://support.microsoft.com/en-gb/excel/functions/xlookup-function), [XMATCH](https://support.microsoft.com/en-us/excel/functions/xmatch-function), [DATE](https://support.microsoft.com/en-us/excel/functions/date-function), [DAYS](https://support.microsoft.com/en-us/excel/functions/days-function) and [Excel's 1900 compatibility behavior](https://learn.microsoft.com/en-us/office/troubleshoot/excel/wrongly-assumes-1900-is-leap-year).

## Discover, inspect and install catalog packages

Open **Capabilities → Plugin packages → Discover workflows → Load or share a plugin catalog**. A catalog is a bounded JSON file containing complete versioned instruction manifests, grouped into categories. It can be loaded through a native file picker or downloaded once from an explicitly entered public raw GitHub/Gist file URL.

The download path accepts only HTTPS URLs at `raw.githubusercontent.com` or `gist.githubusercontent.com`. It disallows credentials, query strings, fragments, redirects and arbitrary hosts. Before a request, a native review shows the exact URL and explains what will be fetched. The request sends no stored account token, browser cookie or ambient HTTP proxy credentials. Responses are streamed under a 512 KB limit, decoded as UTF-8 JSON and fully validated. All entries must use the existing data-only manifest schema; scripts, grants, credentials, extra fields, duplicate IDs and remote package indirection are rejected. A catalog can contain up to 50 packages.

An external entry shows the catalog source and normalized SHA-256 fingerprint, local installation state, recommended connections and the exact instructions. Contents and publisher identity are labelled unverified. **Review catalog package** selects the manifest from the account-owned native snapshot using its catalog digest. **Install reviewed package** then consumes the existing one-use, native-confirmed manifest review. Catalog provenance is included in that final native prompt. Concurrent package revisions, local skill edits, account changes and replaced catalog snapshots invalidate stale operations.

Installation creates an ordinary instruction skill, which must still be selected for each message. Recommended providers and MCP tools require their own setup and selection. Loading, reviewing or installing a package never connects a provider or grants a tool. **Save catalog** exports the loaded snapshot, or the installed packages when there is no loaded snapshot. **Clear loaded catalog** removes the session's discovery source and pending catalog review while preserving already installed packages.

There is no hosted marketplace, publisher verification service, remote executable plugin runtime or background catalog updater. This is an inspectable exchange and installation workflow using public files and the existing versioned local package manager.

A complete inspectable example is included at [examples/workflows.april-catalog.json](../examples/workflows.april-catalog.json). Example catalog schema:

```json
{
  "schema_version": 1,
  "title": "Team writing workflows",
  "packages": [{
    "category": "writing",
    "manifest": {
      "schema_version": 1,
      "id": "team.document-review",
      "version": "1.0.0",
      "name": "Document review",
      "description": "Review supplied prose while preserving evidence.",
      "instructions": "Read the supplied document. Preserve names, numbers and source attribution. Explain substantive revisions. Use only tools selected for this turn.",
      "extensions": [],
      "providers": []
    }
  }]
}
```

## Live provider-calculated routes

In **Connections → Information providers**, select **HeiGIT openrouteservice routes** and enter that provider's separately provisioned key in the native secure field. Credentials remain isolated by account and provider. A Web-enabled turn can then request `live_info.route` with a driving, walking or cycling profile and two to five named coordinate stops in travel order. Location ambiguity must be resolved before a route request; device location is never inferred.

Each call displays the exact stops/profile in a native review before using the provider allowance. The adapter sends one bounded JSON request to a fixed endpoint:

```text
https://api.heigit.org/openrouteservice/v2/directions/{profile}/geojson
```

Supported profiles are `driving-car`, `foot-walking` and `cycling-regular`. The key is sent only in the `Authorization` header. No redirect, retry or fallback provider is followed. Cancellation, account changes or key rotation prevent or discard the result. The returned GeoJSON route, stop indices, geometry, summary and directions are checked before APRIL attaches an exact `april-route` receipt to the response.

The visible card contains route distance, estimated duration, requested stops, provider-snapped stop markers, attribution, a timestamped source receipt and an expandable instruction list. Its trusted SVG schematic supports local zoom/pan/reset. The WebView receives only escaped text and bounded numeric geometry, never a provider script, remote HTML or map tile. Long geometry is sampled to a bounded preview while retaining all stop markers; the card discloses simplification. At most 120 instructions are shown, with any omitted count stated explicitly. Distance and duration remain the exact returned provider totals.

This is an on-demand calculated route snapshot, with no live traffic, transit, current-access guarantee, automatic location tracking or turn-by-turn navigation. Travel conditions and suitability still require checking. It does not provide a continuously refreshed base map.

The current API host is intentional: HeiGIT [announced the new URL structure](https://ask.openrouteservice.org/t/deprecating-api-openrouteservice-org-in-favour-of-api-heigit-org/7912) in April 2026 and [removed the old host on November 24, 2026](https://ask.openrouteservice.org/t/url-api-openrouteservice-org-removed/8189). The [directions documentation](https://giscience.github.io/openrouteservice/api-reference/endpoints/directions/requests-and-return-types) specifies GeoJSON, summary units and instructions. The [API playground](https://playground.heigit.org/) documents authentication and supported request profiles.

## Verification

Offline contract tests exercise formula values and exports, reference translation, overlapping ranges, whole-draft rejection, catalog parsing/limits, native-review consumption, account isolation, provider request bodies/headers, redirects, credential rotation and malformed route responses. Browser tests exercise actual Python-backed catalog review/install and formula-fill flows, plus route zoom and instruction controls. They check that rendering triggers no map or provider request and that stale account responses cannot populate a new account's UI.

These tests do not establish a successful live HeiGIT request, verify a publisher's identity, prove a native macOS credential interaction or compare generated Office files against an installed Office application. Provider coverage and allowances depend on the owner's actual account and plan.
