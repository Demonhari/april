# Space and interactive data views

APRIL 2.8 adds a local workspace for pages, workbooks and presentations, plus bounded geographic and 3-D views and numeric parameter sweeps. These features use the existing account-scoped database and native export controls.

## Work in Space

Open a saved conversation, then choose **Space**. Conversations in the same project see the same collection of Space items. Ungrouped conversations use your account's **Personal Space**. Temporary conversations cannot save Space items.

Choose **New** to create a page, workbook or presentation. Pages use Markdown. Workbooks have a sheet selector, a paged cell grid and an explicit cell-type selector. Raw text beginning with `=` remains literal: select **Formula** to enter a supported typed formula. Numbers and booleans retain their types. Spreadsheet applications calculate the exported formulas; APRIL shows their expressions. The editor mounts at most 160 cells at once.

Presentations have a slide selector, order controls, speaker notes and editors for title, section, bullets, two-column, table, chart, metric and custom-element layouts. Custom elements expose text and position/size fields. Chart series and categories are editable data. A layout change starts a fresh body for that slide while keeping the previously saved revision in history.

**Save revision** writes a validated version. **Preview** previews current edits without saving. **Export saved version** writes the selected revision only after a native destination choice. Pages export as Markdown, text, DOCX or PDF; workbooks as XLSX; presentations as PPTX. A concurrent edit or account change invalidates a pending export. Restoring history appends a revision with the selected old contents and source snapshots.

Response artifact and draft cards include **Edit in Space**. Review the imported content and either save a new item or explicitly choose an existing item of the same type to replace. Image-backed artifacts remain in the original response's reviewed export flow: their transient attachment indices are not persisted as if they were durable image assets. Structured text documents are converted to editable Markdown, so their original typography and page breaks are not an Office round trip.

Items and their history survive deletion of the original conversation. Their saved account and project scopes remain fixed when that conversation moves. The original conversation is optional provenance; use any saved conversation in the item's project to edit it or prepare a revision request. Personal Space keeps ungrouped items discoverable from a new ungrouped conversation. Source snapshots also survive; a deleted draft or removed library source is marked unavailable. Native exports are independent copies. Space items are not automatically published, synchronized or coedited.

## Link and check sources

Expand **Sources and related items** to link up to twenty local Space items, saved drafts or library files. Linked items and drafts must be in the same project or Personal Space. Library files must be linked to the project first. Opening Space and choosing a source make no model or connected-provider request.

A link captures the source's actual local revision or content fingerprint. Saving unrelated edits preserves that snapshot. **Check linked sources** reports whether current local copies changed or became unavailable. It cannot certify remote freshness. **Record current source versions** explicitly advances those snapshots and creates a revision; it does not rewrite the item itself.

To revise the contents, enter a request under **Prepare a revision with APRIL** and choose **Prepare revision message**. The composer receives the saved item, its revision and bounded excerpts of the linked local sources. Nothing is sent automatically. Review the message and select any connected-app or web tools before submitting. Provider access continues through the existing selected per-turn scopes and reviewed action paths.

Limits are 200 items per account, 100 immutable revisions per item, 500 KB per serialized content value, 64 MiB of saved contents/references across revisions, and 20,000 editable cells per workbook. These limits bound local memory and storage use; the existing selected-CSV workspace remains available for larger datasets.

## Geographic coordinates

`april-map` accepts supplied or explicitly sourced latitude/longitude points. The offline view uses an equirectangular coordinate grid, group filtering, fit-to-visible-points and an accessible data table. It has no map tiles, geocoding, routing or live-location service. The following is deliberately an illustrative coordinate dataset:

```april-map
{
  "title": "Illustrative sample positions",
  "description": "Supplied example coordinates, not observations or geocoded addresses.",
  "points": [
    {"label": "Sample A", "latitude": 10, "longitude": 20, "group": "Batch 1", "detail": "Example point."},
    {"label": "Sample B", "latitude": 15, "longitude": 30, "group": "Batch 2"},
    {"label": "Sample C", "latitude": -5, "longitude": 25, "group": "Batch 1"}
  ]
}
```

Each point can include a source `{ "title": "Source label", "url": "https://example.com/source" }`. Such a link is only a reference and opens through the native external-link control after an explicit click. It is not a source-verification receipt. Maps support up to 200 points, latitude from −90 to 90 and longitude from −180 to 180.

## Three-dimensional data

`april-plot3d` renders supplied points and optional wireframe edges with equal coordinate scale and an orthographic projection. Rotation, tilt, group filtering and point selection are local view operations. The data and coordinate table remain unchanged.

```april-plot3d
{
  "title": "Unit coordinate basis",
  "description": "An exact geometric construction in equal arbitrary units.",
  "axes": ["x", "y", "z"],
  "points": [
    {"x": 0, "y": 0, "z": 0, "label": "Origin"},
    {"x": 1, "y": 0, "z": 0, "label": "x unit", "group": "Basis"},
    {"x": 0, "y": 1, "z": 0, "label": "y unit", "group": "Basis"},
    {"x": 0, "y": 0, "z": 1, "label": "z unit", "group": "Basis"}
  ],
  "edges": [[0, 1], [0, 2], [0, 3]]
}
```

Plots support up to 300 points and 600 distinct edges between valid zero-based point indices. Coordinates must be finite and within ±1 billion. Labels, group names and descriptions are escaped text. No custom shaders, scripts, mesh loaders or external resources run in the WebView. General model-authored HTML/JavaScript still belongs to the separately enabled isolated preview runtime.

## Parameter sweeps

Existing `april-scenario` components now include **Explore a parameter range**. Choose a declared input, its start/stop values and 2–101 samples. Other inputs retain their currently displayed values. **Calculate sweep** explicitly calls the local allowlisted arithmetic evaluator and returns exact sample values and a scatter chart. A division-by-zero or unsupported domain stops the sweep with the failing sample value; samples are not silently omitted.

```april-scenario
{
  "title": "Constant-speed distance",
  "description": "Assumes constant speed throughout the duration; this is a calculation, not an observed trip.",
  "inputs": [
    {"id": "speed", "label": "Speed", "value": 4, "min": 0, "max": 20, "unit": "m/s"},
    {"id": "duration", "label": "Duration", "value": 10, "min": 0, "max": 120, "unit": "s"}
  ],
  "outputs": [
    {"label": "Distance", "expression": "speed * duration", "unit": "m", "decimals": 1}
  ]
}
```

Sweeping speed from 0 to 8 with five samples while duration remains 10 seconds produces distances 0, 20, 40, 60 and 80 metres. Formula text, units and assumptions remain visible. Mixed-unit outputs share the chart's numeric axis and must be interpreted with their units. No provider or model request occurs when changing view controls or calculating these samples.

Both spatial blocks can be composed in the existing bounded `april-layout` container.

## Verification

The offline tests cover account/project boundaries, source snapshots, history restoration, bounded payloads, unsafe formulas, native export cancellation and stale revisions, actual XLSX/PPTX exports, spatial schema validation, equal-scale projection, exact sweep values and undefined domains. Browser workflow tests cover page/grid/slide editing, response replacement, source checks, exports, account-change races, rotation and explicit sweep controls. These tests do not establish live macOS or provider behavior.
