"""Bounded local draft transformations. Nothing in this module saves an item.

Pivot summaries preserve source sheets and operate on literal typed values;
formula results, missing values and numeric-looking text are never invented.
"""
import copy
import math
import re

from artifact_schema import NUMBER_FORMATS
from chat import ChatError
from space_workspace import digest, validate_content


def _fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise ChatError("The draft operation has unsupported or missing fields.")


def _column(value, width):
    if type(value) is not int or not 0 <= value < width:
        raise ChatError("Choose an existing worksheet column.")
    return value


def _scalar(value):
    return value.get("value") if isinstance(value, dict) else value


def _formula(value):
    return isinstance(value, dict) and "formula" in value


def _workbook(content):
    if "sheets" not in content:
        content = {**{k: v for k, v in content.items() if k in ("format", "title", "design")},
                   "sheets": [{"name": "Data", **{k: v for k, v in content.items() if k in ("rows", "chart", "charts", "layout")}}]}
    return content


def _sheet(content, index):
    sheets = content["sheets"]
    if type(index) is not int or not 0 <= index < len(sheets):
        raise ChatError("Choose an existing worksheet.")
    return sheets[index]


def _pivot(content, operation):
    _fields(operation, ("type", "sheet", "group_column", "value_column", "aggregate", "name"))
    sheet = _sheet(content, operation["sheet"])
    rows, aggregate, name = sheet["rows"], operation["aggregate"], operation["name"]
    group = _column(operation["group_column"], len(rows[0]))
    value = _column(operation["value_column"], len(rows[0]))
    if not isinstance(aggregate, str) or aggregate not in {"sum", "count", "mean", "min", "max"}:
        raise ChatError("Choose sum, count of rows, mean, minimum or maximum.")
    if len(rows) < 2:
        raise ChatError("A pivot needs a header row and at least one data row.")
    if len(content["sheets"]) >= 30:
        raise ChatError("This workbook already has the maximum 30 worksheets.")
    if not isinstance(name, str) or not name.strip() or any(s["name"].casefold() == name.strip().casefold() for s in content["sheets"]):
        raise ChatError("Choose a new, distinct name for the summary worksheet.")
    groups, skipped_groups, skipped_values = {}, 0, 0
    for row in rows[1:]:
        if _formula(row[group]):
            skipped_groups += 1
            continue
        key_value = _scalar(row[group])
        # Types remain distinct: True, 1 and "1" are separate group keys.
        key = ("number" if type(key_value) in (int, float) else type(key_value).__name__, key_value)
        if key not in groups:
            if len(groups) >= 500:
                raise ChatError("Pivot summaries support up to 500 groups. Narrow the source first.")
            groups[key] = {"label": key_value, "values": [], "count": 0}
        bucket = groups[key]
        bucket["count"] += 1
        if aggregate == "count":
            continue
        raw = row[value]
        number = _scalar(raw)
        if _formula(raw) or type(number) not in (int, float):
            skipped_values += 1
            continue
        bucket["values"].append(number)
    if not groups:
        raise ChatError("No literal group values are available; formula cells are not evaluated by a pivot.")
    header = str(_scalar(rows[0][group]) or "Group")[:500]
    measure = str(_scalar(rows[0][value]) or "Value")[:450]
    output = [[header, "Count of rows" if aggregate == "count" else aggregate.capitalize() + " of " + measure]]
    for bucket in groups.values():
        numbers = bucket["values"]
        if aggregate == "count":
            calculated = bucket["count"]
        elif not numbers:
            calculated = None
        else:
            try:
                calculated = {"sum": lambda: math.fsum(numbers), "mean": lambda: math.fsum(n / len(numbers) for n in numbers),
                              "min": lambda: min(numbers), "max": lambda: max(numbers)}[aggregate]()
            except (OverflowError, ValueError):
                raise ChatError("The aggregate exceeds the supported numeric range.") from None
            if not math.isfinite(calculated) or abs(calculated) > 1e100:
                raise ChatError("The aggregate exceeds the supported numeric range.")
        output.append([bucket["label"], calculated])
    content["sheets"].append({"name": name.strip(), "rows": output})
    return {"operation": "pivot", "source_sheet": sheet["name"], "source_rows": len(rows) - 1,
            "groups": len(groups), "excluded_group_formulas": skipped_groups, "excluded_values": skipped_values,
            "result_sheet": len(content["sheets"]) - 1,
            "note": f"Added {len(groups)} groups from {len(rows) - 1} data rows in {sheet['name']}. "
                    f"Excluded {skipped_groups} rows with formula group keys and {skipped_values} nonnumeric or formula values. "
                    "Blank group keys are kept; groups without numeric values stay blank. This is a literal-value snapshot; source sheets are preserved. Save a revision to keep it."}


def _coordinate(value):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,4})", value)
    if not match:
        raise ChatError("Enter a bounded A1 range such as B2:D20.")
    column = 0
    for char in match[1]:
        column = column * 26 + ord(char) - 64
    return int(match[2]) - 1, column - 1


def _format(content, operation):
    _fields(operation, ("type", "sheet", "range", "number_format"))
    sheet = _sheet(content, operation["sheet"])
    reference, number_format = operation["range"], operation["number_format"]
    if not isinstance(number_format, str) or number_format not in NUMBER_FORMATS:
        raise ChatError("Choose a supported number format.")
    if not isinstance(reference, str) or len(reference) > 24:
        raise ChatError("Enter a bounded A1 range such as B2:D20.")
    parts = reference.strip().upper().split(":")
    if len(parts) not in (1, 2):
        raise ChatError("Choose one cell or one rectangular A1 range.")
    first, last = _coordinate(parts[0]), _coordinate(parts[-1])
    if first[0] > last[0] or first[1] > last[1] or last[0] >= len(sheet["rows"]) or last[1] >= len(sheet["rows"][0]):
        raise ChatError("The format range must fit inside the existing worksheet.")
    changed, formulas = 0, 0
    for r in range(first[0], last[0] + 1):
        for c in range(first[1], last[1] + 1):
            previous = sheet["rows"][r][c]
            if _formula(previous):
                formulas += 1
                continue
            value = _scalar(previous)
            formatted = value if number_format == "General" else {"value": value, "number_format": number_format}
            if previous != formatted:
                sheet["rows"][r][c] = formatted
                changed += 1
    return {"operation": "format", "changed_cells": changed, "skipped_formulas": formulas,
            "note": f"Formatted {changed} literal cells. Kept {formulas} formula cells unchanged; formula formatting is unavailable. "
                    "Values and text types are preserved. Save a revision to keep these edits."}


def _replace(content, operation):
    _fields(operation, ("type", "start", "end", "selected", "replacement"))
    if set(content) != {"body"}:
        raise ChatError("Selected-passage replacement is available for Markdown pages.")
    body, start, end = content["body"], operation["start"], operation["end"]
    selected, replacement = operation["selected"], operation["replacement"]
    # Browser selection offsets count UTF-16 code units. Translate strictly,
    # rejecting surrogate-splitting offsets instead of changing a wrong span.
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 240000:
        raise ChatError("Select a nonempty passage in the current page.")
    if not isinstance(selected, str) or not isinstance(replacement, str) or len(replacement) > 120000:
        raise ChatError("Use a bounded plain-text passage and replacement.")
    raw = body.encode("utf-16-le")
    try:
        before = raw[:start * 2].decode("utf-16-le")
        actual = raw[start * 2:end * 2].decode("utf-16-le")
        after = raw[end * 2:].decode("utf-16-le")
    except UnicodeError:
        raise ChatError("Select complete characters in the current page.") from None
    if end * 2 > len(raw) or actual != selected:
        raise ChatError("The selected passage changed. Select it again before replacing it.")
    content["body"] = before + replacement + after
    if len(content["body"]) > 120000:
        raise ChatError("The revised page exceeds 120,000 characters.")
    return {"operation": "replace", "removed_characters": len(actual), "inserted_characters": len(replacement),
            "note": "Replaced the exact selected passage in this draft. Review the result and save a revision to keep it."}


def transform(kind, title, content, operation):
    """Return a validated draft and provenance; caller must deliberately save."""
    original = validate_content(kind, title, content)
    proposed = copy.deepcopy(original)
    if not isinstance(operation, dict):
        raise ChatError("Choose a supported draft operation.")
    op = operation.get("type")
    if kind == "workbook" and op in ("pivot", "format"):
        proposed = _workbook(proposed)
        receipt = (_pivot if op == "pivot" else _format)(proposed, operation)
    elif kind == "page" and op == "replace":
        receipt = _replace(proposed, operation)
    else:
        raise ChatError("This operation is not available for the selected item type.")
    checked = validate_content(kind, title, proposed)
    return {"content": checked, "source_digest": digest(original), "result_digest": digest(checked), "receipt": receipt, "saved": False}
