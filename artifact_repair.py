"""Explainable layout-repair proposals for validated editable artifacts.

Repairs retain supplied text, formulas, rows and image references. They create
a new specification only; existing exports are immutable. The proposed copy
still needs rendering and review in the intended application.
"""
from copy import deepcopy
import hashlib
import json
import math
import unicodedata

from artifact_design import DEFAULTS, contrast_ratio, quality_warnings
from artifacts import ArtifactError, validate


def spec_digest(spec):
    return hashlib.sha256(json.dumps(spec, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _best_ink(background):
    preferred = max(("162B3A", "FFFFFF"), key=lambda color: contrast_ratio(color, background))
    if contrast_ratio(preferred, background) >= 4.5:
        return preferred
    return max(("000000", "FFFFFF"), key=lambda color: contrast_ratio(color, background))


def _overlap(a, b):
    return (max(0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"])) *
            max(0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"])))


def _contains(outer, inner):
    return (outer["x"] <= inner["x"] and outer["y"] <= inner["y"] and
            outer["x"] + outer["width"] >= inner["x"] + inner["width"] and
            outer["y"] + outer["height"] >= inner["y"] + inner["height"])


def propose_repairs(value):
    original = validate(value)
    if original["format"] not in {"pdf", "docx", "pptx", "xlsx"}:
        raise ArtifactError("Layout repair supports PDF and Office artifacts.")
    spec = deepcopy(original)
    changes = []

    def change(location, description):
        changes.append({"location": location, "description": description})

    style = {**DEFAULTS, **spec.get("design", {})}
    if spec["format"] == "pptx" and spec.get("theme") == "dark" and "design" not in spec:
        style.update(ink="F2F5F8", background="101E2B")
    for key, threshold in (("ink", 4.5), ("accent", 3)):
        if contrast_ratio(style[key], style["background"]) < threshold:
            before = style[key]
            style[key] = _best_ink(style["background"])
            spec["design"] = dict(style)
            change("Document palette", "Change " + key + " from #" + before + " to #" + style[key] + " for clearer contrast.")

    if spec["format"] in {"pdf", "docx"}:
        blocks = spec.get("blocks", [])
        kept = []
        removed = 0
        for block in blocks:
            if block["type"] == "page_break" and (not kept or kept[-1]["type"] == "page_break"):
                removed += 1
            else:
                kept.append(block)
        if kept and kept[-1]["type"] == "page_break":
            kept.pop(); removed += 1
        if removed:
            spec["blocks"] = kept
            change("Document pages", "Remove " + str(removed) + " leading, repeated or trailing page break(s); keep all content blocks.")
        if any(block["type"] == "table" and len(block["headers"]) > 6 for block in blocks) and style["orientation"] != "landscape":
            style["orientation"] = "landscape"; spec["design"] = dict(style)
            change("Document pages", "Use landscape pages to give wide tables more room.")

    elif spec["format"] == "xlsx":
        sheets = spec.get("sheets", [spec])
        for sheet in sheets:
            rows = sheet["rows"]; name = "Worksheet " + sheet.get("name", "Data")
            layout = dict(sheet.get("layout", {}))
            if len(rows[0]) > 8 and layout.get("orientation", style["orientation"]) != "landscape":
                layout["orientation"] = "landscape"
                change(name, "Use landscape printing for this wide worksheet; cell values and formulas stay unchanged.")
            if len(rows) > 40 and layout.get("freeze_panes", "A2") == "A1":
                layout["freeze_panes"] = "A2"
                change(name, "Freeze the first row so its headers remain visible while scrolling.")
            if layout != sheet.get("layout", {}):
                sheet["layout"] = layout

    else:
        # Split long bullet lists only at existing item boundaries. Never
        # summarize, truncate or invent content to make a slide fit.
        expanded = []
        for index, slide in enumerate(spec["slides"], 1):
            location = "Slide " + str(index)
            if slide["layout"] == "bullets" and (sum(len(text) for text in slide["bullets"]) > 1600 or len(slide["bullets"]) > 6):
                chunks, group, total = [], [], 0
                for text in slide["bullets"]:
                    if group and (len(group) >= 5 or total + len(text) > 1200):
                        chunks.append(group); group = []; total = 0
                    group.append(text); total += len(text)
                if group:
                    chunks.append(group)
                if len(chunks) > 1 and len(expanded) + len(chunks) + len(spec["slides"]) - index <= 40:
                    for group in chunks:
                        expanded.append({**slide, "bullets": group})
                    change(location, "Split the bullet list across " + str(len(chunks)) + " slides, preserving each item, title and speaker notes.")
                    continue
            if slide["layout"] == "custom":
                elements = slide["elements"]
                # Move only fully covering rectangular shapes behind text.
                # Partial overlays and image composition remain for review.
                backgrounds = [element for i, element in enumerate(elements) if element["type"] == "shape" and
                               element["shape"] in {"rectangle", "rounded_rectangle"} and
                               any(prior["type"] == "text" and _contains(element, prior) for prior in elements[:i])]
                if backgrounds:
                    ids = {id(item) for item in backgrounds}
                    slide["elements"] = backgrounds + [item for item in elements if id(item) not in ids]
                    elements = slide["elements"]
                    change(location, "Move " + str(len(backgrounds)) + " fully covering background shape(s) behind the text.")
                for position, element in enumerate(elements):
                    if element["type"] != "text":
                        continue
                    backdrop = style["background"]
                    backdrop_box = None
                    for prior in elements[:position]:
                        if prior["type"] == "shape" and _contains(prior, element):
                            backdrop = prior["fill"]
                            backdrop_box = prior
                    if contrast_ratio(element["color"], backdrop) < 3:
                        old = element["color"]; element["color"] = _best_ink(backdrop)
                        change(location + ", text " + str(position + 1), "Change text color from #" + old + " to #" + element["color"] + " against its known background.")
                    size = element["font_size"]
                    capacity = max(1, (element["width"] * 72 - 14.4) / (size * .52))
                    def units(line):
                        return sum(2 if unicodedata.east_asian_width(c) in {"W", "F"} else 0 if unicodedata.combining(c) else 1 for c in line)
                    lines = sum(max(1, math.ceil(units(line) / capacity)) for line in element["text"].split("\n"))
                    height = round((lines * size * 1.2 + 7.2) / 72 + .03, 3)
                    if height <= element["height"] or element["y"] + height > 7.35:
                        continue
                    candidate = {**element, "height": height}
                    if backdrop_box and not _contains(backdrop_box, candidate):
                        continue
                    if any(other is not element and other["type"] in {"text", "image"} and _overlap(candidate, other) > _overlap(element, other) + .001 for other in elements):
                        continue
                    old = element["height"]; element["height"] = height
                    change(location + ", text " + str(position + 1), "Increase text-box height from " + str(old) + " to " + str(height) + " inches within unused slide space; keep the font size.")
            expanded.append(slide)
        spec["slides"] = expanded
    spec = validate(spec)
    return {"spec": spec, "changes": changes, "source_spec_sha256": spec_digest(original),
            "proposal_sha256": spec_digest(spec), "checks_before": quality_warnings(original),
            "checks_after": quality_warnings(spec), "changed": spec != original,
            "note": "This is a proposed copy. The original file is unchanged. Review the actual exported pages before saving; layout estimates cannot certify visual quality."}
