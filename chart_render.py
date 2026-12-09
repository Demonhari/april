"""Bounded, accessible data charts rendered entirely as trusted static SVG.

Only data enters this module. Labels are escaped; no supplied markup, colors,
URLs, event handlers or executable chart configuration are accepted.
"""
import math
import csv
import io
from html import escape

from artifacts import ArtifactError, clean as _clean

COLORS = ("#2878b5", "#d86717", "#238566", "#9752ac", "#bf425a", "#65722d", "#527a91", "#93633d")
MAX_POINTS = 250
MAX_SERIES = 8


def _number(value):
    if type(value) not in (int, float) or abs(value) > 1e100 or not math.isfinite(value):
        raise ArtifactError("Charts need finite numeric values.")
    return value


def clean(value, maximum):
    result = _clean(value, maximum)
    if any(c in result for c in ("\ufffe", "\uffff")):
        raise ArtifactError("Chart text contains unsupported Unicode characters.")
    return result


def validate_chart(data):
    if not isinstance(data, dict) or set(data) - {"title", "type", "labels", "values", "series", "description", "x_label", "y_label", "stacked", "y_min", "y_max", "x_values", "x_coordinate_label"}:
        raise ArtifactError("Unsupported chart fields.")
    kind = data.get("type")
    if kind not in {"bar", "line", "scatter", "pie"}:
        raise ArtifactError("Choose a bar, line, scatter or pie chart.")
    result = {"type": kind, "title": clean(data.get("title", "Chart"), 160),
              "description": clean(data.get("description", ""), 2000),
              "x_label": clean(data.get("x_label", ""), 100), "y_label": clean(data.get("y_label", ""), 100)}
    stacked = data.get("stacked", False)
    if type(stacked) is not bool or stacked and kind != "bar":
        raise ArtifactError("Stacking is available only for bar charts.")
    result["stacked"] = stacked
    for key in ("y_min", "y_max"):
        if key in data:
            if kind == "pie":raise ArtifactError("Pie charts have no numeric axis bounds.")
            result[key] = _number(data[key])
    if "values" in data and "series" in data:
        raise ArtifactError("Choose one values list or named series.")
    series = data.get("series", [{"name": result["y_label"] or "Value", "values": data.get("values")}])
    if not isinstance(series, list) or not 1 <= len(series) <= MAX_SERIES or kind == "pie" and len(series) != 1:
        raise ArtifactError("Use one to eight series; a pie has one series.")
    labels = data.get("labels")
    if kind != "scatter":
        if not isinstance(labels, list) or not 1 <= len(labels) <= MAX_POINTS:
            raise ArtifactError("Charts support one to 250 labels.")
        result["labels"] = [clean(label, 100) for label in labels]
    elif labels is not None or "values" in data:
        raise ArtifactError("Scatter series use points with numeric x and y coordinates.")
    if "x_values" in data:
        coordinates = data["x_values"]
        if kind != "line" or not isinstance(coordinates, list) or len(coordinates) != len(result["labels"]):
            raise ArtifactError("Numeric line coordinates must match every label; other chart types use their existing axes.")
        coordinates = [_number(value) for value in coordinates]
        if any(a >= b for a, b in zip(coordinates, coordinates[1:])):
            raise ArtifactError("Line coordinates must increase in the supplied row order. Use a scatter chart for unordered points.")
        result["x_values"] = coordinates
        result["x_coordinate_label"] = clean(data.get("x_coordinate_label", "Horizontal coordinate"), 100).strip()
        if not result["x_coordinate_label"]:
            raise ArtifactError("Give the horizontal coordinates a nonempty label including their units where needed.")
    elif "x_coordinate_label" in data:
        raise ArtifactError("A coordinate label requires numeric line coordinates.")
    checked, names = [], set()
    for item in series:
        fields = {"name", "points"} if kind == "scatter" else {"name", "values"}
        if not isinstance(item, dict) or set(item) != fields:
            raise ArtifactError("Each series needs a name and its values or points.")
        name = clean(item["name"], 100).strip()
        if not name or name in names:
            raise ArtifactError("Chart series need distinct nonempty names.")
        names.add(name)
        if kind == "scatter":
            points = item["points"]
            if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
                raise ArtifactError("Each scatter series supports one to 250 points.")
            values = []
            for point in points:
                if isinstance(point, (list, tuple)) and len(point) == 2:
                    values.append({"x": _number(point[0]), "y": _number(point[1]), "label": ""})
                elif isinstance(point, dict) and {"x", "y"} <= set(point) <= {"x", "y", "label"}:
                    values.append({"x": _number(point["x"]), "y": _number(point["y"]), "label": clean(point.get("label", ""), 100)})
                else:
                    raise ArtifactError("A scatter point needs x, y and an optional label.")
            checked.append({"name": name, "points": values})
        else:
            values = item["values"]
            if not isinstance(values, list) or len(values) != len(result["labels"]):
                raise ArtifactError("Series must match the label count.")
            checked.append({"name": name, "values": [_number(value) for value in values]})
    result["series"] = checked
    if kind == "pie" and (any(value < 0 for value in checked[0]["values"]) or sum(checked[0]["values"]) <= 0):
        raise ArtifactError("Pie values must be nonnegative with a positive total.")
    if kind != "pie" and ("y_min" in result or "y_max" in result):
        values = [point["y"] for item in checked for point in item["points"]] if kind == "scatter" else [value for item in checked for value in item["values"]]
        if stacked:
            values = [sum(max(0,item["values"][i]) for item in checked) for i in range(len(result["labels"]))] + [sum(min(0,item["values"][i]) for item in checked) for i in range(len(result["labels"]))]
        if kind == "bar":values.append(0)
        lo, hi = _range(values)
        lo, hi = result.get("y_min",lo), result.get("y_max",hi)
        if lo >= hi or min(values) < lo or max(values) > hi:
            raise ArtifactError("Axis bounds must be increasing and include all data and the bar baseline.")
    return result


def _fmt(value):
    return format(value, ".5g") if value else "0"


def _text(x, y, value, *, anchor="middle", size=12):
    return f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="currentColor" font-size="{size}">{escape(str(value))}</text>'


def _range(values, zero=False):
    low, high = min(values), max(values)
    if zero:
        low, high = min(0, low), max(0, high)
    if low == high:
        extra = abs(low) * .1 or 1
        low, high = low - extra, high + extra
    return low, high


def _table(spec):
    if spec["type"] == "scatter":
        headers = ["Series", spec["x_label"] or "X", spec["y_label"] or "Y", "Label"]
        rows = [[series["name"], point["x"], point["y"], point["label"]] for series in spec["series"] for point in series["points"]]
    else:
        headers = [spec["x_label"] or "Category"] + [series["name"] for series in spec["series"]]
        rows = [[label] + [series["values"][index] for series in spec["series"]] for index, label in enumerate(spec["labels"])]
        if "x_values" in spec:
            headers.insert(1, spec["x_coordinate_label"])
            for index, row in enumerate(rows):
                row.insert(1, spec["x_values"][index])
    return ('<details class="chart-data"><summary>View data</summary><div class="table-scroll"><table><caption>' + escape(spec["title"]) +
            '</caption><thead><tr>' + ''.join('<th scope="col">' + escape(value) + '</th>' for value in headers) +
            '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + escape(str(value)) + '</td>' for value in row) + '</tr>' for row in rows) +
            '</tbody></table></div></details>')


def _csv(spec):
    """Spreadsheet-safe clipboard data; labels never become formulas."""
    if spec["type"] == "scatter":
        rows = [["Series", spec["x_label"] or "X", spec["y_label"] or "Y", "Label"]]
        rows += [[series["name"], point["x"], point["y"], point["label"]]
                 for series in spec["series"] for point in series["points"]]
    else:
        rows = [[spec["x_label"] or "Category"] + [series["name"] for series in spec["series"]]]
        rows += [[label] + [series["values"][index] for series in spec["series"]]
                 for index, label in enumerate(spec["labels"])]
        if "x_values" in spec:
            rows[0].insert(1, spec["x_coordinate_label"])
            for index, row in enumerate(rows[1:]):
                row.insert(1, spec["x_values"][index])
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    for row in rows:
        writer.writerow(["'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value for value in row])
    return stream.getvalue()


def _controls(spec):
    result = '<div class="chart-actions"><button type="button" class="chart-copy-data" data-chart-csv="' + escape(_csv(spec), quote=True) + '">Copy CSV data</button></div>'
    if len(spec["series"]) > 1:
        result += '<fieldset class="chart-series-controls"><legend>Visible series</legend>'
        for index, series in enumerate(spec["series"]):
            result += '<label><input type="checkbox" checked data-chart-toggle="' + str(index) + '"> ' + escape(series["name"]) + '</label>'
        result += '</fieldset><output class="chart-series-status" aria-live="polite">All series shown. Axes stay fixed when a series is hidden.</output>'
    return result


def render_chart(data):
    spec = validate_chart(data)
    kind, series = spec["type"], spec["series"]
    svg = ['<svg viewBox="0 0 800 450" class="rich-chart" role="img" aria-label="' + escape(spec["title"], quote=True) + '">',
           '<title>' + escape(spec["title"]) + '</title><desc>' + escape(spec["description"] or "Exact values are available in the accompanying chart data table.") + '</desc>']
    if kind == "pie":
        total, angle = sum(series[0]["values"]), -math.pi / 2
        positive = sum(value > 0 for value in series[0]["values"])
        for index, (label, value) in enumerate(zip(spec["labels"], series[0]["values"])):
            if value == 0:
                continue
            end = angle + value / total * math.tau
            color = COLORS[index % len(COLORS)]
            tip = escape(f"{label}: {value} ({value / total:.1%})")
            if positive == 1:
                svg.append(f'<circle cx="310" cy="210" r="150" fill="{color}"><title>{tip}</title></circle>')
            else:
                x1, y1 = 310 + 150 * math.cos(angle), 210 + 150 * math.sin(angle)
                x2, y2 = 310 + 150 * math.cos(end), 210 + 150 * math.sin(end)
                svg.append(f'<path d="M310 210 L{x1:.3f} {y1:.3f} A150 150 0 {int(end-angle > math.pi)} 1 {x2:.3f} {y2:.3f} Z" fill="{color}" stroke="currentColor" stroke-width=".5"><title>{tip}</title></path>')
            if value / total >= .045:
                middle = (angle + end) / 2
                svg.append(_text(310 + 100 * math.cos(middle), 215 + 100 * math.sin(middle), f"{value / total:.0%}"))
            angle = end
        for index, label in enumerate(spec["labels"][:14]):
            svg.append(f'<rect x="510" y="{38 + index * 25}" width="12" height="12" fill="{COLORS[index % len(COLORS)]}"/>')
            svg.append(_text(530, 49 + index * 25, label[:30], anchor="start"))
        if len(spec["labels"]) > 14:
            svg.append(_text(510, 415, "More categories in chart data", anchor="start"))
    else:
        left, right, top, bottom = 76, 766, 24, 350
        if kind == "scatter":
            xlo, xhi = _range([point["x"] for item in series for point in item["points"]])
            low, high = _range([point["y"] for item in series for point in item["points"]])
        elif spec["stacked"]:
            sums = [sum(max(0, item["values"][i]) for item in series) for i in range(len(spec["labels"]))]
            sums += [sum(min(0, item["values"][i]) for item in series) for i in range(len(spec["labels"]))]
            low, high = _range(sums, zero=True)
        else:
            low, high = _range([value for item in series for value in item["values"]], zero=kind == "bar")
        low, high = spec.get("y_min",low), spec.get("y_max",high)
        def y(value):
            return bottom - (value - low) / (high - low) * (bottom - top)
        for tick in range(6):
            value = low + (high - low) * tick / 5
            yy = y(value)
            svg.append(f'<path d="M{left} {yy:.3f} H{right}" stroke="currentColor" opacity=".15"/>')
            svg.append(_text(left - 10, yy + 4, _fmt(value), anchor="end"))
        svg.append(f'<path d="M{left} {top} V{bottom} H{right}" fill="none" stroke="currentColor"/>')
        if kind == "scatter":
            def x(value):
                return left + (value - xlo) / (xhi - xlo) * (right - left)
            for tick in range(6):
                value = xlo + (xhi - xlo) * tick / 5
                svg.append(_text(x(value), bottom + 23, _fmt(value)))
            for si, item in enumerate(series):
                svg.append('<g data-chart-series="' + str(si) + '">')
                for point in item["points"]:
                    tip = escape(f'{item["name"]}: ({point["x"]}, {point["y"]}) {point["label"]}')
                    svg.append(f'<circle cx="{x(point["x"]):.3f}" cy="{y(point["y"]):.3f}" r="4" fill="{COLORS[si]}" opacity=".8"><title>{tip}</title></circle>')
                svg.append('</g>')
        else:
            step = (right - left) / len(spec["labels"])
            stride = max(1, math.ceil(len(spec["labels"]) / 10))
            if "x_values" in spec:
                xlo, xhi = _range(spec["x_values"])
                positions = [left + (value - xlo) / (xhi - xlo) * (right - left) for value in spec["x_values"]]
                # Tick labels may be sparse in clustered observations. Every
                # data point still appears at its supplied numeric position.
                ticks, previous = {0, len(positions) - 1}, positions[0]
                for i, position in enumerate(positions[1:-1], 1):
                    if position - previous >= 90 and positions[-1] - position >= 90:
                        ticks.add(i)
                        previous = position
            else:
                positions = [left + step * (i + .5) for i in range(len(spec["labels"]))]
                ticks = {i for i in range(len(positions)) if i % stride == 0 or i == len(positions) - 1}
            for i, label in enumerate(spec["labels"]):
                if i in ticks:
                    svg.append(_text(positions[i], bottom + 23, label[:13]))
            positive, negative = [0] * len(spec["labels"]), [0] * len(spec["labels"])
            for si, item in enumerate(series):
                svg.append('<g data-chart-series="' + str(si) + '">')
                coordinates = []
                for i, value in enumerate(item["values"]):
                    xx, yy = positions[i], y(value)
                    tip = escape(f'{spec["labels"][i]} · {item["name"]}: {value}')
                    if kind == "bar":
                        if spec["stacked"]:
                            totals = positive if value >= 0 else negative
                            start, end = totals[i], totals[i] + value
                            totals[i] = end
                            x0, width = xx - step * .38, step * .76
                        else:
                            start, end = 0, value
                            width = step * .76 / len(series)
                            x0 = xx - step * .38 + si * width
                        y0, y1 = y(start), y(end)
                        svg.append(f'<rect x="{x0:.3f}" y="{min(y0,y1):.3f}" width="{width:.3f}" height="{abs(y1-y0):.3f}" fill="{COLORS[si]}"><title>{tip}</title></rect>')
                    else:
                        coordinates.append(f'{xx:.3f},{yy:.3f}')
                        svg.append(f'<circle cx="{xx:.3f}" cy="{yy:.3f}" r="3" fill="{COLORS[si]}"><title>{tip}</title></circle>')
                if kind == "line":
                    svg.append('<polyline points="' + ' '.join(coordinates) + f'" fill="none" stroke="{COLORS[si]}" stroke-width="2"/>')
                svg.append('</g>')
        svg.append(_text((left + right) / 2, 401, spec["x_label"]))
        if spec["y_label"]:
            svg.append('<text x="16" y="190" transform="rotate(-90 16 190)" fill="currentColor" font-size="12" text-anchor="middle">' + escape(spec["y_label"]) + '</text>')
        for si, item in enumerate(series):
            x0, y0 = 76 + (si % 4) * 175, 420 + (si // 4) * 20
            svg.append(f'<rect x="{x0}" y="{y0-10}" width="12" height="12" fill="{COLORS[si]}"/>')
            svg.append(_text(x0 + 18, y0, item["name"][:23], anchor="start"))
    svg.append('</svg>')
    axis_note = ('<p class="caption">Horizontal spacing follows ' + escape(spec["x_coordinate_label"]) + '; all supplied observations are retained.</p>') if "x_values" in spec else ''
    return '<section class="rich-card data-chart"><strong>' + escape(spec["title"]) + '</strong><p>' + escape(spec["description"]) + '</p>' + ''.join(svg) + axis_note + _controls(spec) + _table(spec) + '</section>'
