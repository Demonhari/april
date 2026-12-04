"""Render a bounded, non-executable Mermaid flowchart subset as static SVG."""
import re
from html import escape

NODE = r"([A-Za-z][A-Za-z0-9_]{0,20})(?:\[([^\[\]\r\n]{1,80})\])?"
EDGE = re.compile(r"^" + NODE + r"\s*-->\s*" + NODE + r"\s*;?$")
DECL = re.compile(r"^" + NODE + r"\s*;?$")

def flowchart_svg(source):
    if not isinstance(source, str) or len(source) > 3000:
        return None
    lines = [line.strip() for line in source.splitlines() if line.strip()]
    if not lines or not re.fullmatch(r"(?:flowchart|graph)\s+(?:TD|TB)", lines[0], re.I):
        return None
    labels, edges = {}, []
    for line in lines[1:]:
        match = EDGE.fullmatch(line)
        if match:
            a, label_a, b, label_b = match.groups()
            if a == b:
                return None
            for key, label in ((a,label_a),(b,label_b)):
                if key not in labels or label:
                    labels[key] = label or key
            edges.append((a,b))
        else:
            match = DECL.fullmatch(line)
            if not match:
                return None
            key,label = match.groups()
            if key not in labels or label:
                labels[key] = label or key
        if len(labels) > 12 or len(edges) > 20:
            return None
    if not edges:
        return None
    incoming = {key: set() for key in labels}
    for a,b in edges:
        incoming[b].add(a)
    layers, placed = [], set()
    while len(placed) < len(labels):
        layer = [key for key in labels if key not in placed and incoming[key] <= placed]
        if not layer or len(layer) > 4:
            return None
        layers.append(layer)
        placed.update(layer)
    width = 180 * max(map(len,layers)) + 24
    height = 88 * len(layers) + 12
    positions = {key: (width / 2 + (i - (len(layer)-1)/2)*180, 12 + row*88)
                 for row,layer in enumerate(layers) for i,key in enumerate(layer)}
    parts = ['<div class="diagram-scroll"><svg class="flow-diagram" xmlns="http://www.w3.org/2000/svg" '
             f'viewBox="0 0 {width} {height}" role="img" aria-label="Architecture flowchart">']
    for a,b in edges:
        x,y = positions[a]
        xx,yy = positions[b]
        mid = (y+48+yy)/2
        parts.append(f'<path class="diagram-edge" d="M{x} {y+48} V{mid} H{xx} V{yy-5}"/>')
        parts.append(f'<path class="diagram-arrow" d="M{xx-4} {yy-8} L{xx} {yy} L{xx+4} {yy-8} Z"/>')
    for key,label in labels.items():
        x,y = positions[key]
        # Use bounded text, not foreignObject, model SVG, links or HTML.
        words = label.split()
        rows, line = [], ""
        for word in words:
            if len(word) > 23:
                word = word[:22]+"…"
            if line and len(line+" "+word) > 23:
                rows.append(line)
                line = word
            else:
                line = (line+" "+word).strip()
        if line:
            rows.append(line)
        if len(rows) > 2:
            rows = [rows[0],rows[1][:20]+"…"]
        parts.append(f'<rect class="diagram-node" x="{x-79}" y="{y}" width="158" height="48" rx="9"/>')
        for i,line in enumerate(rows):
            ty = y+27+(i-(len(rows)-1)/2)*15
            parts.append(f'<text x="{x}" y="{ty}" text-anchor="middle">{escape(line)}</text>')
    parts.append("</svg></div>")
    return "".join(parts)
