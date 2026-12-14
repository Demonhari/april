"""Bounded local draft transformations. Nothing in this module saves an item.

Pivot summaries preserve source sheets and operate on literal typed values;
formula results, missing values and numeric-looking text are never invented.
"""
import copy
import csv
from decimal import Decimal
import io
import math
import re

from artifact_schema import MAX_CELLS, MAX_WORKBOOK_COLUMNS, MAX_WORKBOOK_ROWS, NUMBER_FORMATS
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


def _paste(content, operation):
    """Replace one explicit rectangle with pasted data, never formula text."""
    _fields(operation, ("type", "sheet", "start", "text", "mode"), ("expand",))
    sheet = _sheet(content, operation["sheet"])
    start, text, mode = operation["start"], operation["text"], operation["mode"]
    if not isinstance(start, str) or len(start) > 12:
        raise ChatError("Choose the top-left cell of the pasted range, such as B2.")
    first = _coordinate(start.strip().upper())
    if not isinstance(text, str) or not text or len(text) > 100000:
        raise ChatError("Paste between one and 100,000 characters of tab-separated values.")
    if not isinstance(mode, str) or mode not in {"text", "values"}:
        raise ChatError("Choose plain text or numbers and booleans for pasted cells.")
    expand = operation.get("expand", False)
    if type(expand) is not bool:
        raise ChatError("Choose whether the pasted range may expand the draft worksheet.")
    try:
        rows = [row or [""] for row in csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)]
    except csv.Error:
        raise ChatError("The pasted data has incomplete quoted cells. Use rectangular tab-separated values.") from None
    if not rows or not 1 <= len(rows[0]) <= 100 or len(rows) * len(rows[0]) > 5000 or any(len(row) != len(rows[0]) for row in rows):
        raise ChatError("Paste one rectangular range containing at most 5,000 cells and 100 columns.")
    old_height, old_width = len(sheet["rows"]), len(sheet["rows"][0])
    height, width = max(old_height, first[0] + len(rows)), max(old_width, first[1] + len(rows[0]))
    if height != old_height or width != old_width:
        if not expand:
            raise ChatError("The pasted range must fit inside the existing worksheet. Choose Expand worksheet to fit or add rows and columns first.")
        total = sum(len(s["rows"]) * len(s["rows"][0]) for s in content["sheets"])
        if height > MAX_WORKBOOK_ROWS or width > MAX_WORKBOOK_COLUMNS or total - old_height * old_width + height * width > MAX_CELLS:
            raise ChatError("The expanded draft would exceed workbook row, column or cell limits.")
        for row in sheet["rows"]:
            row.extend([None] * (width - old_width))
        sheet["rows"].extend([[None] * width for _ in range(height - old_height)])
    converted, changed, formulas = 0, 0, 0
    for ri, row in enumerate(rows):
        for ci, text_value in enumerate(row):
            value = text_value
            if mode == "values":
                if text_value == "":
                    value = None
                elif text_value.upper() in {"TRUE", "FALSE"}:
                    value = text_value.upper() == "TRUE"
                elif re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text_value):
                    numeric = float(text_value)
                    # Preserve long identifiers, leading zeroes and underflowing
                    # values as text across the JavaScript/native JSON boundary.
                    if math.isfinite(numeric) and abs(numeric) <= 1e100 and (not numeric.is_integer() or abs(numeric) <= 9007199254740991):
                        if Decimal(str(numeric)) == Decimal(text_value):
                            value = int(numeric) if numeric.is_integer() else numeric
                converted += not isinstance(value, str)
            r, c = first[0] + ri, first[1] + ci
            previous = sheet["rows"][r][c]
            formulas += _formula(previous)
            if isinstance(previous, dict) and "number_format" in previous:
                value = {"value": value, "number_format": previous["number_format"]}
            # bool and numeric zero/one are distinct cell types.
            if type(previous) is not type(value) or type(_scalar(previous)) is not type(_scalar(value)) or previous != value:
                changed += 1
            sheet["rows"][r][c] = value
    return {"operation": "paste", "changed_cells": changed, "replaced_formulas": formulas,
            "converted_values": converted, "rows": len(rows), "columns": len(rows[0]),
            "added_rows": height - old_height, "added_columns": width - old_width,
            "note": f"Updated a {len(rows)} × {len(rows[0])} rectangle starting at {start.strip().upper()}; "
                    f"{changed} cells changed and {formulas} existing formulas were replaced. "
                    + (f"Expanded the draft by {height - old_height} rows and {width - old_width} columns. " if height != old_height or width != old_width else "")
                    + (f"Converted {converted} numbers, booleans or blanks; identifiers and other text stay literal. " if mode == "values" else "All pasted cells remain literal text. ")
                    + "Existing number formats are kept. Review the draft and save a revision to keep it."}


def _bounded_range(reference, rows):
    if not isinstance(reference, str) or len(reference) > 24:
        raise ChatError("Enter a bounded A1 range such as B2:D20.")
    parts = reference.strip().upper().split(":")
    if len(parts) not in (1, 2):
        raise ChatError("Choose one cell or one rectangular A1 range.")
    first, last = _coordinate(parts[0]), _coordinate(parts[-1])
    if first[0] > last[0] or first[1] > last[1] or last[0] >= len(rows) or last[1] >= len(rows[0]):
        raise ChatError("The copy and destination ranges must fit inside the existing worksheet.")
    return first, last


def _fill(content, operation):
    """Copy a snapshotted range, translating only validated typed formulas."""
    from openpyxl.formula.translate import Translator, TranslatorError
    from openpyxl.utils.cell import get_column_letter
    _fields(operation, ("type", "sheet", "source", "destination"))
    sheet = _sheet(content, operation["sheet"])
    rows = sheet["rows"]
    (sr, sc), (er, ec) = _bounded_range(operation["source"], rows)
    (dr, dc), (fr, fc) = _bounded_range(operation["destination"], rows)
    height, width = er - sr + 1, ec - sc + 1
    target_height, target_width = fr - dr + 1, fc - dc + 1
    if target_height * target_width > 5000:
        raise ChatError("Copy at most 5,000 destination cells at a time.")
    if target_height % height or target_width % width:
        raise ChatError("The destination dimensions must be exact multiples of the source range dimensions.")
    snapshot = copy.deepcopy([row[sc:ec + 1] for row in rows[sr:er + 1]])
    changed, formulas, replaced = 0, 0, 0
    for r in range(dr, fr + 1):
        for c in range(dc, fc + 1):
            source_r, source_c = (r - dr) % height, (c - dc) % width
            value = copy.deepcopy(snapshot[source_r][source_c])
            if _formula(value):
                origin = f"{get_column_letter(sc + source_c + 1)}{sr + source_r + 1}"
                destination = f"{get_column_letter(c + 1)}{r + 1}"
                try:
                    value["formula"] = Translator(value["formula"], origin=origin).translate_formula(destination)
                except (TranslatorError, ValueError, TypeError):
                    raise ChatError("Copying this range would create an invalid formula reference. Adjust the source or destination.") from None
                formulas += 1
            previous = rows[r][c]
            replaced += _formula(previous)
            if type(previous) is not type(value) or type(_scalar(previous)) is not type(_scalar(value)) or previous != value:
                changed += 1
            rows[r][c] = value
    # transform() validates every translated reference and the final dependency
    # graph before returning anything; invalid/circular edits cannot be applied.
    return {"operation": "fill", "changed_cells": changed, "translated_formulas": formulas,
            "replaced_formulas": replaced, "source": operation["source"].strip().upper(),
            "destination": operation["destination"].strip().upper(),
            "note": f"Copied {height} × {width} source cells into {target_height} × {target_width} destination cells; "
                    f"{changed} cells changed and {formulas} formulas copied with relative references translated. "
                    "Absolute references, literal text and number formats are preserved. Overlaps use the original source values. "
                    "Review the draft and save a revision to keep it."}


def _arrange(content, operation):
    _fields(operation, ("type", "slide", "elements", "action"))
    slide, indices, action = operation["slide"], operation["elements"], operation["action"]
    if type(slide) is not int or not 0 <= slide < len(content["slides"]) or content["slides"][slide]["layout"] != "custom":
        raise ChatError("Choose an existing custom slide.")
    elements = content["slides"][slide]["elements"]
    actions = {"left", "center", "right", "top", "middle", "bottom", "horizontal", "vertical", "width", "height", "size", "front", "back"}
    if not isinstance(action, str) or action not in actions:
        raise ChatError("Choose a supported alignment, size or layer operation.")
    if (not isinstance(indices, list) or not indices or len(indices) > 40
            or any(type(i) is not int or not 0 <= i < len(elements) for i in indices) or len(set(indices)) != len(indices)):
        raise ChatError("Select distinct components from the current slide.")
    indices = sorted(indices)
    selected = [elements[i] for i in indices]
    minimum = 1 if action in {"front", "back"} else 3 if action in {"horizontal", "vertical"} else 2
    if len(selected) < minimum:
        raise ChatError(f"Select at least {minimum} components for this operation.")
    if action in {"front", "back"}:
        remaining = [element for i, element in enumerate(elements) if i not in indices]
        content["slides"][slide]["elements"] = remaining + selected if action == "front" else selected + remaining
    elif action in {"width", "height", "size"}:
        dimensions = ("width", "height") if action == "size" else (action,)
        for element in selected[1:]:
            for dimension in dimensions:
                element[dimension] = selected[0][dimension]
            if element["x"] + element["width"] > 13.334 or element["y"] + element["height"] > 7.501:
                raise ChatError("Matching these dimensions would put a component outside the slide. Move it inward first.")
    else:
        axis, dimension = ("x", "width") if action in {"left", "center", "right", "horizontal"} else ("y", "height")
        start = min(element[axis] for element in selected)
        end = max(element[axis] + element[dimension] for element in selected)
        if action in {"horizontal", "vertical"}:
            gap = (end - start - math.fsum(element[dimension] for element in selected)) / (len(selected) - 1)
            if gap < -0.000001:
                raise ChatError("The selection needs more space to distribute components without overlap.")
            position = start
            for element in sorted(selected, key=lambda element: element[axis]):
                element[axis] = round(position, 6)
                position += element[dimension] + max(0, gap)
        else:
            for element in selected:
                position = start if action in {"left", "top"} else end - element[dimension] if action in {"right", "bottom"} else (start + end - element[dimension]) / 2
                element[axis] = round(position, 6)
    return {"operation": "arrange", "slide": slide, "selected_elements": len(indices), "action": action,
            "note": f"Arranged {len(indices)} selected components on slide {slide + 1}. "
                    "Match-size operations use the lowest numbered selected component; layer operations keep relative order. "
                    "Preview the exported slides and save a revision to keep these edits."}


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


def _mention(content, operation):
    """Parse one exact, literal suggestion without interpreting prose as code."""
    _fields(operation, ("type", "text"))
    text = operation["text"]
    if not isinstance(text, str) or not 1 <= len(text) <= 1500 or any(c in text for c in "\r\n\t\0"):
        raise ChatError("Choose one @APRIL edit on a single line.")
    text = text.strip()
    result = {"operation": "mention"}
    if content.get("format") == "xlsx":
        match = re.fullmatch(r"@APRIL +set +sheet +([1-9]\d?) +([A-Z]{1,3}[1-9]\d{0,4}) *= *(.+)", text, re.I | re.ASCII)
        if not match:
            raise ChatError("Try @APRIL set sheet 1 B2 = 42")
        index, cell, value = int(match[1])-1, match[2].upper(), match[3]
        sheet = _sheet(content, index)
        r, c = _coordinate(cell)
        if r >= len(sheet["rows"]) or c >= len(sheet["rows"][0]):
            raise ChatError("Choose a cell inside this sheet.")
        prior = sheet["rows"][r][c]
        if _formula(prior):
            raise ChatError("Choose a literal cell. Edit existing formulas in the grid.")
        # Quote the one field so even quote characters stay part of the value.
        _paste(content, {"type": "paste", "text": '"' + value.replace('"', '""') + '"',
                         "sheet": index, "start": cell, "mode": "values"})
        result.update(target=f"{sheet['name']}!{cell}", before=prior, after=sheet["rows"][r][c],
                      result_sheet=index, row=r, column=c)
    else:
        match = re.fullmatch(r"@APRIL +set +slide +([1-9]\d?) +(title|subtitle|notes|bullet +[1-8]) *= *(.+)", text, re.I | re.ASCII)
        if not match:
            raise ChatError("Try @APRIL set slide 1 title = Quarter in review")
        index, field, value = int(match[1])-1, match[2].lower(), match[3]
        if index >= len(content["slides"]):
            raise ChatError("Choose a slide in this presentation.")
        slide = content["slides"][index]
        if field.startswith("bullet"):
            bullet = int(field[-1])-1
            if bullet >= len(slide.get("bullets", [])):
                raise ChatError("Choose an existing bullet.")
            prior = slide["bullets"][bullet]
            slide["bullets"][bullet] = value
        else:
            if field == "subtitle" and field not in slide:
                raise ChatError("Choose a slide with a subtitle.")
            prior = slide.get(field, "")
            slide[field] = value
        result.update(target=f"Slide {index+1} · {field}", before=prior, after=value, slide=index)
    return result


def transform(kind, title, content, operation):
    """Return a validated draft and provenance; caller must deliberately save."""
    original = validate_content(kind, title, content)
    proposed = copy.deepcopy(original)
    if not isinstance(operation, dict):
        raise ChatError("Choose a supported draft operation.")
    op = operation.get("type")
    if kind in ("workbook", "presentation") and op == "mention":
        if kind == "workbook":
            proposed = _workbook(proposed)
        receipt = _mention(proposed, operation)
    elif kind == "workbook" and op in ("pivot", "format", "paste", "fill"):
        proposed = _workbook(proposed)
        receipt = {"pivot": _pivot, "format": _format, "paste": _paste, "fill": _fill}[op](proposed, operation)
    elif kind == "presentation" and op == "arrange":
        receipt = _arrange(proposed, operation)
    elif kind == "page" and op == "replace":
        receipt = _replace(proposed, operation)
    else:
        raise ChatError("This operation is not available for the selected item type.")
    checked = validate_content(kind, title, proposed)
    return {"content": checked, "source_digest": digest(original), "result_digest": digest(checked), "receipt": receipt, "saved": False}
