"""Bounded, data-only response composition and local what-if calculations.

Expressions are parsed into a small arithmetic tree. No Python or JavaScript
is evaluated, no external resources load, and changing inputs never sends them
to a model or provider.
"""
import ast
import json
import math
import operator
import re
from html import escape

from artifacts import ArtifactError, clean


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
             ast.Mod: operator.mod, ast.Pow: operator.pow}
DISPLAY_KINDS = {"april-card", "april-table", "april-comparison", "april-chart", "april-data",
                 "april-sources", "april-evidence", "april-timeline", "april-quiz",
                 "april-scenario", "april-places", "april-products", "april-images",
                 "april-weather", "april-market", "april-sports", "april-hourly",
                 "april-rates", "april-standings", "april-map", "april-plot3d"}

GUIDANCE = """Use an april-scenario JSON fence for an interactive numeric what-if model: {title,description?,inputs:[{id,label,value,min?,max?,step?,unit?}],outputs:[{label,expression,unit?,decimals?}]}. Use one to eight named numeric inputs and one to six outputs. Expressions contain only declared input IDs, numbers, parentheses and + - * / // % **; functions, attributes and arbitrary code are unavailable. State units and assumptions. Users explicitly calculate scenarios locally; inputs are never sent automatically. For a coherent response containing several related views use april-layout: {title,description?,columns:1|2,components:[{kind:'april-card'|'april-table'|'april-comparison'|'april-chart'|'april-sources'|'april-evidence'|'april-timeline'|'april-quiz'|'april-scenario',data:{...}}]}. Up to eight existing data-only components may be composed; do not nest layouts. Use one column for wide tables and detailed evidence. A scenario is a calculation from stated assumptions, not observed data or a verified forecast."""


def _number(value, limit=1e12):
    if type(value) not in (int, float) or abs(value) > limit or not math.isfinite(value):
        raise ArtifactError("Scenario numbers must be finite and within the supported range.")
    return value


def _expression(source, names):
    if not isinstance(source, str) or not source.strip() or len(source) > 256:
        raise ArtifactError("Use an arithmetic expression of up to 256 characters.")
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise ArtifactError("Invalid scenario expression.") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > 80:
        raise ArtifactError("The scenario expression is too complex.")
    for node in nodes:
        if isinstance(node, ast.Constant):
            _number(node.value)
        elif isinstance(node, ast.Name):
            if node.id not in names:
                raise ArtifactError("A scenario expression references an undeclared input.")
        elif type(node) not in (ast.Expression, ast.Load, ast.BinOp, ast.UnaryOp,
                               ast.UAdd, ast.USub, *OPERATORS):
            raise ArtifactError("Scenarios accept only declared numbers and arithmetic operators.")
    return tree.body


def validate_scenario(data):
    if not isinstance(data, dict) or set(data) - {"title", "description", "inputs", "outputs"}:
        raise ArtifactError("Unsupported scenario fields.")
    inputs, outputs = data.get("inputs"), data.get("outputs")
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 8 or not isinstance(outputs, list) or not 1 <= len(outputs) <= 6:
        raise ArtifactError("A scenario needs one to eight inputs and one to six outputs.")
    result = {"title": clean(data.get("title", "What-if calculation"), 160),
              "description": clean(data.get("description", ""), 2000), "inputs": [], "outputs": []}
    names = set()
    for item in inputs:
        if not isinstance(item, dict) or set(item) - {"id", "label", "value", "min", "max", "step", "unit"} or not {"id", "label", "value"} <= set(item):
            raise ArtifactError("Scenario inputs need an ID, label and value.")
        ident = item["id"]
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", ident) or ident in names:
            raise ArtifactError("Scenario inputs need distinct ordinary identifiers.")
        names.add(ident)
        value = _number(item["value"])
        low, high = _number(item.get("min", -1e12)), _number(item.get("max", 1e12))
        step = _number(item.get("step", 1))
        if not low <= value <= high or low == high or step <= 0:
            raise ArtifactError("Choose valid input bounds, default values and positive steps.")
        result["inputs"].append({"id": ident, "label": clean(item["label"], 160), "value": value,
                                 "min": low, "max": high, "step": step, "unit": clean(item.get("unit", ""), 40)})
    for item in outputs:
        if not isinstance(item, dict) or set(item) - {"label", "expression", "unit", "decimals"} or not {"label", "expression"} <= set(item):
            raise ArtifactError("Scenario outputs need a label and expression.")
        _expression(item["expression"], names)
        decimals = item.get("decimals", 2)
        if type(decimals) is not int or not 0 <= decimals <= 8:
            raise ArtifactError("Choose zero to eight decimal places.")
        result["outputs"].append({"label": clean(item["label"], 160), "expression": item["expression"],
                                  "unit": clean(item.get("unit", ""), 40), "decimals": decimals})
    return result


def evaluate_scenario(spec, values):
    spec = validate_scenario(spec)
    if not isinstance(values, dict) or set(values) != {row["id"] for row in spec["inputs"]}:
        raise ArtifactError("Provide exactly the declared scenario inputs.")
    numbers = {}
    for row in spec["inputs"]:
        value = _number(values[row["id"]])
        if not row["min"] <= value <= row["max"]:
            raise ArtifactError("The value for " + row["label"] + " is outside its stated bounds.")
        numbers[row["id"]] = value

    def visit(node):
        if isinstance(node, ast.Constant):
            return _number(node.value)
        if isinstance(node, ast.Name):
            return numbers[node.id]
        if isinstance(node, ast.UnaryOp):
            value = visit(node.operand)
            return _number(value if isinstance(node.op, ast.UAdd) else -value, 1e100)
        left, right = visit(node.left), visit(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 12 or abs(left) > 1e10):
            raise ArtifactError("Scenario exponent exceeds the supported range.")
        return _number(OPERATORS[type(node.op)](left, right), 1e100)

    output = []
    for row in spec["outputs"]:
        try:
            value = visit(_expression(row["expression"], numbers))
        except (ZeroDivisionError, OverflowError, TypeError, ValueError, RecursionError):
            raise ArtifactError("The selected values cannot be calculated. Check division by zero and the expression's range.") from None
        output.append({"label": row["label"], "value": value, "formatted": format(value, "." + str(row["decimals"]) + "f"), "unit": row["unit"]})
    return {"inputs": numbers, "outputs": output,
            "note": "Calculated locally from these inputs and the displayed formulas. Scenario assumptions are not verified observations."}


def render_scenario(data):
    spec = validate_scenario(data)
    encoded = escape(json.dumps(spec, ensure_ascii=True, separators=(",", ":")), quote=True)
    output = ['<section class="rich-card scenario-block" data-spec="' + encoded + '"><strong>' + escape(spec["title"]) + '</strong>',
              '<p>' + escape(spec["description"]) + '</p><div class="scenario-inputs">']
    for row in spec["inputs"]:
        label = row["label"] + (" (" + row["unit"] + ")" if row["unit"] else "")
        output.append('<label>' + escape(label) + '<input type="number" class="scenario-input" data-input="' + row["id"] +
                      '" value="' + str(row["value"]) + '" min="' + str(row["min"]) + '" max="' + str(row["max"]) +
                      '" step="any" data-step="' + str(row["step"]) + '"></label>')
    output.append('</div><button type="button" class="scenario-calculate">Calculate scenario</button><button type="button" class="scenario-reset">Reset inputs</button><output class="scenario-results" aria-live="polite">Choose Calculate to see results.</output>')
    output.append('<details><summary>Formulas and assumptions</summary>' + ''.join('<p><strong>' + escape(row["label"]) + '</strong>: <code>' + escape(row["expression"]) + '</code>' + (' · ' + escape(row["unit"]) if row["unit"] else '') + '</p>' for row in spec["outputs"]) +
                  '<p class="caption">Calculating here is local and makes no model or provider request. These calculations use the stated assumptions and do not verify them.</p></details></section>')
    return ''.join(output)


def sweep_scenario(data, values, input_id, start, stop, steps=21):
    """Explicit bounded sensitivity calculation; a domain failure stops it.

    Invalid samples must not be silently dropped and joined into a misleading
    curve. This returns the exact sampled values and a static data chart.
    """
    from chart_render import render_chart
    spec = validate_scenario(data)
    evaluate_scenario(spec, values)
    row = next((item for item in spec["inputs"] if item["id"] == input_id), None)
    if row is None or type(steps) is not int or not 2 <= steps <= 101:
        raise ArtifactError("Choose a declared input and two to 101 samples.")
    start, stop = _number(start), _number(stop)
    if not row["min"] <= start < stop <= row["max"]:
        raise ArtifactError("Choose an increasing sweep range inside the input's stated bounds.")
    samples, series = [], [{"name": str(index + 1) + ". " + output["label"][:54] + (" (" + output["unit"] + ")" if output["unit"] else ""), "points": []} for index, output in enumerate(spec["outputs"])]
    for index in range(steps):
        point = start if index == 0 else stop if index == steps - 1 else start + (stop - start) * index / (steps - 1)
        try:
            calculated = evaluate_scenario(spec, {**values, input_id: point})
        except ArtifactError as exc:
            raise ArtifactError("The sweep is undefined at " + row["label"] + " = " + str(point) + ": " + str(exc)) from None
        samples.append({"input": point, "outputs": calculated["outputs"]})
        for output, target in zip(calculated["outputs"], series):
            target["points"].append([point, output["value"]])
    chart = {"type": "scatter", "title": spec["title"][:130] + " — parameter sweep", "x_label": (row["label"] + (" (" + row["unit"] + ")" if row["unit"] else ""))[:100],
             "y_label": "Output values (units in legend)", "series": series,
             "description": "One input varies while the other displayed inputs stay fixed. Samples are calculations, not observations."}
    return {"input": row, "rows": samples, "chart": chart, "chart_html": render_chart(chart),
            "note": "Calculated locally from " + str(steps) + " evenly spaced samples. No model or provider was contacted. Mixed-unit outputs share a numeric axis; compare their units before interpreting magnitude."}


def render_layout(data, render_component):
    if not isinstance(data, dict) or set(data) - {"title", "description", "columns", "components"}:
        raise ArtifactError("Unsupported response layout fields.")
    columns = data.get("columns", 1)
    components = data.get("components")
    if type(columns) is not int or columns not in (1, 2) or not isinstance(components, list) or not 1 <= len(components) <= 8:
        raise ArtifactError("A response layout needs one or two columns and one to eight components.")
    output = ['<section class="response-layout"><h3>' + escape(clean(data.get("title", ""), 160)) + '</h3><p>' + escape(clean(data.get("description", ""), 2000)) + '</p><div class="response-layout-grid response-layout-' + str(columns) + '">']
    total = 0
    for component in components:
        if not isinstance(component, dict) or set(component) != {"kind", "data"} or not isinstance(component["kind"], str) or component["kind"] not in DISPLAY_KINDS:
            raise ArtifactError("Layouts contain supported data components only; nested layouts and action proposals are unavailable.")
        source = json.dumps(component["data"], ensure_ascii=True, separators=(",", ":"))
        total += len(source)
        if total > 150000:
            raise ArtifactError("The combined response layout exceeds its content limit.")
        rendered = render_component(component["kind"], source)
        if not rendered:
            raise ArtifactError("A response layout component could not be validated.")
        output.append('<div class="response-layout-cell">' + rendered + '</div>')
    return ''.join(output) + '</div></section>'
