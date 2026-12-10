# Workbook, slide and chart editing updates

These changes improve local Space editing and data-only rich responses. They use the existing account-scoped workspace, revision checks and exact export-review path. Transforming a draft does not save it, send a message, export a file or execute formula text.

## Paste and revise worksheet ranges

Open a workbook in **Space**, then expand **Paste a rectangular cell range**. Paste tab-separated cells, choose the top-left destination and apply the range to the draft. Quoted tabs and multiline cells use ordinary TSV/CSV quoting rules. The operation reports the rectangle size, changed cells, replaced formulas and any expansion.

The default **Keep every cell as text** mode preserves every supplied string. **Recognize numbers, booleans and blanks** explicitly converts bounded decimal numbers, `TRUE`/`FALSE` and empty cells. Leading-zero identifiers, integers outside JavaScript's exact integer range, decimals that would lose their supplied precision, underflowing numbers and formula-looking text remain strings. Pasting never creates formulas; choose the existing **Formula** cell type when a formula is intended. Existing number formats are preserved on replaced literal cells.

The rectangle normally must fit within the existing sheet. **Expand worksheet to fit** explicitly adds blank rows and columns to the editable draft, preserving the original rectangle and other sheets. Expansion obeys the workbook's 20,000-row, 100-column and 500,000-total-cell limits. Each paste accepts at most 5,000 cells and 100,000 characters; cells retain their existing text-length and content validation limits. Uneven rows, invalid quoting, out-of-range destinations and invalid resulting workbooks fail without partially changing the draft or saved source.

Review the cells and choose **Preview**. **Save revision** records the exact new revision using the existing expected-revision check. Saved XLSX export preserves literal text beginning with `=`, formulas elsewhere in the sheet and selected number formats.

**Copy and fill formulas** copies an existing cell or rectangular range into another rectangle on the same worksheet. Destination dimensions must be exact multiples of the source dimensions, allowing a row, column or block to repeat. Relative references move with each copied formula, while `$` absolute references remain fixed. Literal strings, Boolean values and number formats retain their types. Overlapping ranges use an immutable source snapshot. Both ranges must fit the existing worksheet; at most 5,000 destination cells are changed at once. The complete resulting workbook is validated before it replaces the draft, so out-of-bounds translated references and cycles reject the entire operation. Saving remains a separate revision-checked action.

## Local formula preview

Preview now supports typed numeric, text and Boolean results. Formula evaluation operates on a bounded expression tree and validated references inside the selected workbook. It never evaluates Python or JavaScript, follows external references or changes stored values or exported formula expressions.

Supported operators are arithmetic `+ - * / ^`, unary `+ -`, percent `%`, text concatenation `&`, parentheses and comparisons `= <> < <= > >=`. Comparisons distinguish numbers, text and Boolean values; text comparisons ignore case, and numeric-looking text is not converted into numbers. Incompatible ordered comparisons are unavailable. Blank references compare with zero or an empty string according to the other operand.

| Function group | Local subset |
| --- | --- |
| Basic aggregation | `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `COUNTBLANK`, `PRODUCT`, `MEDIAN` |
| Statistics and products | `STDEV.S`, `STDEV.P`, `VAR.S`, `VAR.P`, `SUMPRODUCT` |
| Arithmetic and rounding | `ABS`, `SQRT`, `INT`, `SIGN`, `POWER`, `MOD`, `ROUND`, `ROUNDUP`, `ROUNDDOWN`, `TRUNC` |
| Conditions and logic | `IF`, `IFERROR`, `AND`, `OR`, `NOT` |
| Conditional aggregates | `COUNTIF`, `SUMIF`, `AVERAGEIF`, `COUNTIFS`, `SUMIFS`, `AVERAGEIFS` |
| Exact lookup | `VLOOKUP`, `HLOOKUP`, `INDEX`, `MATCH`, `XLOOKUP`, `XMATCH` |
| Bounded text | `LEN`, `LEFT`, `RIGHT`, `MID`, `LOWER`, `UPPER`, `TRIM`, `CONCATENATE`, `CONCAT`, `TEXTJOIN`, `EXACT`, `FIND`, `SUBSTITUTE`, `REPLACE` |
| Type inspection | `ISBLANK`, `ISNUMBER`, `ISTEXT`, `ISLOGICAL` |
| Numeric date calculations | `DATE`, `YEAR`, `MONTH`, `DAY`, `EOMONTH`, `WEEKDAY`, `DAYS` |

`IF` evaluates only the selected branch. `IFERROR` handles supported value or arithmetic errors, including a missing exact lookup result. It cannot turn an unsupported function, unavailable formula dependency or exhausted reference budget into a successful fallback. Dependency validation remains conservative across all referenced branches, so an inactive branch cannot make a circular workbook valid.

Lookup modes are deliberately specific: `VLOOKUP` and `HLOOKUP` require an explicit final `FALSE` or `0`; `MATCH` requires an explicit final `0`. `INDEX` returns one bounded cell, using a vector index or explicit row and column. Approximate matching, wildcard patterns and array-returning index selections are not calculated locally. Conditional aggregate ranges must have exactly the same dimensions; criteria support exact text or typed values and ordinary comparison operators, without wildcard patterns. Numeric aggregates ignore nonnumeric range entries rather than inventing numeric values from text.

`XLOOKUP` and `XMATCH` support exact mode `0` with a one-dimensional lookup range, forward search `1` or reverse search `-1`. Omitted modes use exact forward search. Wildcard characters are literal in this exact mode. `XLOOKUP` requires a return range with the same shape and evaluates its optional missing-value fallback only when no match exists. Approximate, binary, wildcard and spilling-array modes stay explicitly unavailable. Workbook exports preserve the original formula text; spreadsheet application/version support still determines how those formulas recalculate outside APRIL.

Date previews use numeric serial values in the exported workbook's 1900 date system, including Excel's historical serial `60` compatibility behavior. `DATE` normalizes month/day overflow; `EOMONTH` finds a month end; `WEEKDAY` supports return types 1–3 and 11–17. Text-date parsing depends on locale and is deliberately unavailable. No device clock, timezone or volatile `TODAY`/`NOW` value is inferred. `DAYS` preserves fractional differences when both arguments are numeric.

Rounding digits are bounded to -15 through 15. Text results are bounded to 2,000 characters. Formula token, reference and dependency budgets remain enforced; text or arithmetic errors, unsupported syntax and exhausted budgets have explicit unavailable outcomes. Some formulas accepted for native XLSX export, including `CEILING`, `FLOOR` and `MROUND`, still require a spreadsheet application to calculate. This is a local preview subset, not a complete Excel engine, locale implementation or Office recalculation service.

## Arrange editable slide components

For a **Custom elements** slide, select components using their checkboxes. A focused component can also be selected with Space or Enter. Existing drag and arrow-key movement and exact coordinate fields remain available.

**Arrange selected components** supports left/center/right and top/middle/bottom alignment, horizontal or vertical distribution, matching width/height/both dimensions, and bringing selections to the front or sending them to the back. Alignment uses the selected bounding rectangle. Matching dimensions uses the lowest numbered selected component. Distribution needs at least three components and enough space to avoid overlap. Layer changes preserve relative order within selected and unselected components.

Operations preserve text, image references, styles, notes and untouched components. Invalid selections or a resize that would leave the slide fail without changing the source. The arrangement remains an unsaved draft until **Save revision**. PPTX export retains editable native shapes and text. The editor stage is an approximate arrangement; use the existing export-review workflow to inspect actual rendered slide bytes and remaining page-level warnings.

## Proportional horizontal spacing for line charts

`april-chart` line data can now supply one finite, strictly increasing numeric `x_values` entry per label, with an optional `x_coordinate_label` describing its meaning and units. The renderer places points proportionally to those coordinates and keeps every observation, series, original label and value. Coordinates also appear in **View data** and copied CSV, so chart geometry remains inspectable. Sparse tick labels prevent clustered observations from obscuring each other; data points are not sampled or removed. Existing series visibility and chart/table controls continue to work with fixed axes.

For example:

```json
{
  "type": "line",
  "title": "Measured response",
  "x_label": "Elapsed time",
  "labels": ["0 seconds", "2 seconds", "20 seconds"],
  "x_values": [0, 2, 20],
  "x_coordinate_label": "Seconds",
  "series": [{"name": "Response", "values": [1, 3, 4]}]
}
```

`april-data` derives elapsed-day coordinates for increasing ISO dates such as `2024-02-28`, `2024-02-29` and `2024-03-09`, preserving leap-day spacing. An explicitly requested numeric line also uses proportional spacing. Default numeric datasets still use scatter charts. Unordered numeric line coordinates fail validation instead of silently sorting the data. Repeated or unordered dates, invalid dates, timestamps and timezone-bearing strings do not trigger automatic date-line inference. No timezone conversion is guessed.

Numeric coordinates are limited to line charts; other chart types retain their existing axes. All chart content remains validated data rendered by trusted code. Supplied markup, scripts, event handlers and executable chart configuration are not accepted.

## Verification

`tests/test_artifact_editor_updates.py` exercises numerical and typed results, unused branches, resource-limit visibility, exact lookup and conditional aggregate semantics, unchanged exported XLSX formulas, literal pasted XLSX cell types, explicit expansion bounds, editable PPTX shapes and geometry, preserved notes, irregular/leap-day spacing, numeric line positions, malformed coordinates and escaping. Existing formula, dependency, rich-data, export and Space tests cover integration behavior.

`tests/test_artifact_editor_updates_ui.py` drives the composed application UI through paste, invalid-paste correction, component selection and alignment, explicit revision save, and account changes while a transform is pending. Its transform boundary calls the actual Python transformation implementation. These tests require a usable Chromium browser; a missing local browser is an environment skip and is not a passed UI workflow. CI's `APRIL_REQUIRE_UI_BROWSER=1` keeps the browser requirement mandatory. Live macOS Office rendering and visual review remain separate from these offline tests.
