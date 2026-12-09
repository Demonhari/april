"""Data-only tables with conservative, explainable automatic chart choices."""
from datetime import date
from html import escape
import re

from artifact_schema import table
from artifacts import ArtifactError, clean
from chart_render import render_chart, validate_chart
from rich_components import render as render_component


GUIDANCE = """
Use april-data for a bounded dataset when a chart and an inspectable table help. Schema: {"title":"Sales","headers":["Month","Amount"],"rows":[["2026-01-01",10],["2026-02-01",12]],"presentation":"auto"}. Optional description (2000 chars), x (zero-based column), series (one to eight zero-based columns), presentation auto/table/bar/line/scatter. Up to 300 rows and 12 columns. Auto chooses chronological ISO-date lines with elapsed-day spacing, numeric scatter or category bars only when all selected values are finite numbers and there are at most 250 rows; otherwise it retains a table. Explicit line charts with numeric horizontal values require increasing row order and use proportional spacing. Dates must be date-only YYYY-MM-DD; timestamps and timezone conversion are not inferred. No numeric text coercion, omitted rows, aggregation or invented values. State sources and units outside the dataset or in its description. Use april-layout for complementary source-backed components when grouping helps.
"""


def compose(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "headers", "rows", "presentation", "x", "series"}:
        raise ArtifactError("Unsupported dataset fields.")
    checked = {"title": clean(data.get("title", "Data"), 160), "description": clean(data.get("description", ""), 2000),
               **table(data, max_rows=300, max_columns=12)}
    headers, rows = checked["headers"], checked["rows"]
    presentation = data.get("presentation", "auto")
    if not isinstance(presentation, str) or presentation not in {"auto", "table", "bar", "line", "scatter"}:
        raise ArtifactError("Choose auto, table, bar, line or scatter presentation.")
    x = data.get("x", 0)
    if type(x) is not int or not 0 <= x < len(headers):
        raise ArtifactError("Choose an existing data column for the horizontal axis.")
    numeric = lambda value: type(value) in (int, float)
    default_series = [i for i in range(len(headers)) if i != x and rows and all(numeric(row[i]) for row in rows)]
    series = data.get("series", default_series[:8])
    if (not isinstance(series, list) or len(series) > 8 or
            any(type(i) is not int or not 0 <= i < len(headers) or i == x for i in series) or len(set(series)) != len(series)):
        raise ArtifactError("Choose up to eight distinct numeric series columns, excluding the horizontal axis.")
    def fallback(reason):
        if presentation not in ("auto", "table"):
            raise ArtifactError(reason)
        return {"table": checked, "chart": None, "view": "table", "reason": reason}
    if not rows or len(rows) > 250 or not series:
        return fallback("Table retained: chart views need 1–250 rows and at least one numeric series. No rows are sampled or removed.")
    if any(not all(numeric(row[i]) for row in rows) for i in series):
        return fallback("Table retained: selected series contain missing or nonnumeric values. Numeric-looking text is not converted.")
    if any(not headers[i].strip() or len(headers[i]) > 100 for i in series) or len({headers[i] for i in series}) != len(series):
        return fallback("Table retained: chart series need distinct, nonempty names of at most 100 characters.")
    axis_numeric = all(numeric(row[x]) for row in rows)
    chronological = False
    if all(isinstance(row[x], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[x]) for row in rows):
        try:
            dates = [date.fromisoformat(row[x]) for row in rows]
            chronological = len(dates) > 1 and all(a < b for a, b in zip(dates, dates[1:]))
        except ValueError:
            pass
    chart_type = ("scatter" if axis_numeric else "line" if chronological else "bar") if presentation in ("auto", "table") else presentation
    chart = {"title": checked["title"], "description": checked["description"], "type": chart_type, "x_label": headers[x][:100]}
    if chart_type == "scatter":
        if not axis_numeric:
            return fallback("Scatter charts require numeric values on both axes.")
        chart["series"] = [{"name": headers[i], "points": [[row[x], row[i]] for row in rows]} for i in series]
    else:
        if any(row[x] is None or isinstance(row[x], bool) or len(str(row[x])) > 100 for row in rows):
            return fallback("Table retained: chart category labels must be supplied and fit within 100 characters.")
        chart["labels"] = [str(row[x]) for row in rows]
        chart["series"] = [{"name": headers[i], "values": [row[i] for row in rows]} for i in series]
        if chart_type == "line" and chronological:
            chart["x_values"] = [(value - dates[0]).days for value in dates]
            chart["x_coordinate_label"] = "Days since " + rows[0][x]
        elif chart_type == "line" and axis_numeric:
            chart["x_values"] = [row[x] for row in rows]
            chart["x_coordinate_label"] = headers[x][:100] or "Horizontal coordinate"
    reason = {"scatter": "Numeric horizontal and vertical values shown as points.", "line": "Rows shown in supplied order as a line; no observations are added.", "bar": "Categories shown in supplied order as bars; repeated labels are not aggregated."}[chart_type]
    if chart_type == "line" and chronological:
        reason = "Increasing ISO dates detected; horizontal distances represent elapsed days. The original date labels and every observation stay in supplied order."
    elif chart_type == "line" and axis_numeric:
        reason = "The line uses proportional numeric horizontal spacing in supplied increasing order; no observations are added."
    omitted = len(headers) - len(series) - 1
    if omitted:
        reason += f" {omitted} other column(s) remain available in the complete table."
    reason += f" All {len(rows)} source rows are retained."
    return {"table": checked, "chart": validate_chart(chart), "view": "table" if presentation == "table" else "chart", "reason": reason}


def render_data(data):
    composed = compose(data)
    view, chart = composed["view"], composed["chart"]
    result = '<section class="rich-card data-presentation" data-default-view="' + view + '">'
    if chart:
        result += '<div class="rich-actions" role="group" aria-label="Dataset view"><button type="button" data-data-view="chart" aria-pressed="' + str(view == "chart").lower() + '">Chart</button><button type="button" data-data-view="table" aria-pressed="' + str(view == "table").lower() + '">Complete table</button></div>'
        # validate_chart returns normalized fields; render_chart validates again
        # and accepts all of them, including stacked=false.
        result += '<div class="data-view-chart"' + (' hidden' if view != "chart" else '') + '>' + render_chart(chart) + '</div>'
    result += '<div class="data-view-table"' + (' hidden' if view != "table" else '') + '>' + render_component("april-table", composed["table"]) + '</div>'
    return result + '<p class="caption data-view-note">' + escape(composed["reason"]) + '</p></section>'
