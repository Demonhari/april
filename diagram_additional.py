"""Two more small Mermaid grammars using static, escaped SVG only."""
import math
import re
from html import escape

from diagram import _node, graph_svg, label, svg_document, text, wrapped


def mindmap(source):
    lines = [(len(line) - len(line.lstrip(" ")), line.strip()) for line in source.splitlines()
             if line.strip() and not line.strip().startswith("%%")]
    if not lines or lines[0][1] != "mindmap" or "\t" in source:
        raise ValueError("Mind maps use spaces for indentation.")
    nodes, edges, stack = {}, [], []
    root_indent = None
    for indent, value in lines[1:]:
        if not value or len(nodes) >= 48 or re.search(r"::|:::|^icon\(|^click\s|^style\s", value):
            raise ValueError("Unsupported mind map annotation.")
        if root_indent is None:
            root_indent = indent
        elif indent <= root_indent:
            raise ValueError("A mind map needs exactly one root.")
        # Explicit Mermaid shapes are accepted; ordinary text is a label.
        try:
            _, spec, consumed = _node(value)
            shaped = consumed == len(value) and spec.get("explicit")
        except ValueError:
            shaped = False
        if not shaped:
            if any(marker in value for marker in ("[", "]", "{", "}", "((", "))")):
                raise ValueError("Unsupported mind map shape.")
            spec = {"label": label(value), "shape": "rectangle"}
        ident = "n" + str(len(nodes))
        if stack and indent > stack[-1][0]:
            parent = stack[-1][1]
        else:
            existing = {depth for depth, _ in stack}
            if stack and indent not in existing:
                raise ValueError("Mind map indentation does not match an ancestor level.")
            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1] if stack else None
        if len(stack) >= 9:
            raise ValueError("Mind maps support at most nine levels.")
        nodes[ident] = spec
        if parent:
            edges.append({"a": parent, "b": ident, "label": "", "head": "none"})
        stack.append((indent, ident))
    if not nodes:
        raise ValueError("The mind map has no nodes.")
    return graph_svg(nodes, edges, "LR", title="Mind map")


def quadrant(lines):
    title, axes, quadrants, points = "Quadrant chart", {}, {}, []
    for line in lines[1:]:
        if line.startswith("title "):
            title = label(line[6:]); continue
        match = re.fullmatch(r"([xy])-axis\s+(.+?)\s*-->\s*(.+)", line)
        if match:
            if match[1] in axes:
                raise ValueError("Repeated quadrant axis.")
            axes[match[1]] = (label(match[2]), label(match[3])); continue
        match = re.fullmatch(r"quadrant-([1-4])\s+(.+)", line)
        if match:
            if match[1] in quadrants:
                raise ValueError("Repeated quadrant label.")
            quadrants[match[1]] = label(match[2]); continue
        match = re.fullmatch(r"(.{1,220}?)\s*:\s*\[\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*\]", line)
        if not match or len(points) >= 48:
            raise ValueError("Unsupported quadrant point.")
        x, y = float(match[2]), float(match[3])
        caption = label(match[1])
        if not caption or not math.isfinite(x) or not math.isfinite(y) or not 0 <= x <= 1 or not 0 <= y <= 1:
            raise ValueError("Quadrant points need coordinates from zero to one.")
        if any(point[0] == caption for point in points):
            raise ValueError("Quadrant point labels must be distinct.")
        points.append((caption, x, y))
    if not points:
        raise ValueError("The quadrant chart has no points.")
    parts = [text(400, 30, title, size=17)]
    left, top, width, height = 100, 75, 600, 420
    colors = ("#2878b5", "#238566", "#d86717", "#9752ac")
    positions = {"1":(left+width/2,top), "2":(left,top), "3":(left,top+height/2), "4":(left+width/2,top+height/2)}
    for index, (key, (x, y)) in enumerate(positions.items()):
        parts.append(f'<rect x="{x}" y="{y}" width="{width/2}" height="{height/2}" fill="{colors[index]}" opacity=".08"/>')
        if key in quadrants:
            for offset, row in enumerate(wrapped(quadrants[key], 32, 2)):
                parts.append(text(x+width/4, y+20+offset*15, row, size=12))
    parts.append(f'<rect x="{left}" y="{top}" width="{width}" height="{height}" fill="none" stroke="currentColor"/>')
    parts.append(f'<path d="M{left+width/2} {top} V{top+height} M{left} {top+height/2} H{left+width}" fill="none" stroke="currentColor" opacity=".4"/>')
    for axis, defaults in (("x", ("0", "1")), ("y", ("0", "1"))):
        lower, upper = axes.get(axis, defaults)
        if axis == "x":
            parts.append(text(left, top+height+30, lower[:45], anchor="start"))
            parts.append(text(left+width, top+height+30, upper[:45], anchor="end"))
        else:
            parts.append(text(left-15, top+height, lower[:14], anchor="end"))
            parts.append(text(left-15, top+12, upper[:14], anchor="end"))
    for caption, x, y in points:
        cx, cy = left+x*width, top+(1-y)*height
        parts.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="5" fill="currentColor"><title>' + escape(f"{caption}: ({x:g}, {y:g})") + '</title></circle>')
        anchor = "end" if x > .85 else "start"
        parts.append(text(cx-8 if anchor == "end" else cx+8, cy-8 if y < .95 else cy+19, caption[:30], anchor=anchor, size=11))
    summary = "; ".join(f"{caption}: x={x:g}, y={y:g}" for caption, x, y in points)
    return svg_document(title, 800, 550, parts, summary)
