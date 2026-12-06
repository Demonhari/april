"""Bounded geographic and spatial data views with no map tiles or executable code."""
import json
import math
from html import escape

from artifacts import ArtifactError, clean
from citations import source_url

GUIDANCE = """For supplied geographic coordinates use an april-map JSON fence: {title,description?,points:[{label,latitude,longitude,group?,detail?,source?:{title,url}}]}. It is an offline equirectangular coordinate map with local category filters and fit-to-points; it has no road, route, live-location or map-tile service. Use at most 200 points and actual supplied or explicitly sourced coordinates, never guess an address's location. For an interactive 3-D dataset or wireframe use april-plot3d: {title,description?,axes:[x_label,y_label,z_label],points:[{x,y,z,label?,group?}],edges?:[[0,1],...]}. Coordinates are finite, the view preserves equal axis scale, and the owner can rotate and inspect the data locally. Use at most 300 points and 600 edges between distinct zero-based point indices. The points are supplied or calculated data; describe units and assumptions, and do not describe a sketch as a measured scientific model. Both blocks can be used in april-layout. Existing april-scenario blocks include a local parameter sweep that samples one declared input with other inputs held fixed; explain the valid range and assumptions."""


def number(value, minimum=-1e9, maximum=1e9):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ArtifactError("Coordinates must be finite numbers within the supported range.")
    return value


def _base(data, optional):
    if not isinstance(data, dict) or set(data) - {"title", "description", "points", *optional}:
        raise ArtifactError("Unsupported spatial component fields.")
    return {"title": clean(data.get("title", "Coordinate view"), 160), "description": clean(data.get("description", ""), 2000)}


def validate_map(data):
    result = _base(data, ())
    points = data.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= 200:
        raise ArtifactError("A coordinate map supports one to two hundred points.")
    result["points"] = []
    for item in points:
        if not isinstance(item, dict) or set(item) - {"label", "latitude", "longitude", "group", "detail", "source"}:
            raise ArtifactError("Unsupported map point fields.")
        point = {"label": clean(item.get("label", "Point"), 160), "latitude": number(item.get("latitude"), -90, 90),
                 "longitude": number(item.get("longitude"), -180, 180), "group": clean(item.get("group", ""), 60),
                 "detail": clean(item.get("detail", ""), 1000)}
        if "source" in item:
            source = item["source"]
            if not isinstance(source, dict) or set(source) != {"title", "url"} or not source_url(source["url"]):
                raise ArtifactError("Use a source title and a public HTTPS source URL.")
            point["source"] = {"title": clean(source["title"], 160), "url": source["url"]}
        result["points"].append(point)
    return result


def validate_plot3d(data):
    result = _base(data, {"axes", "edges"})
    axes = data.get("axes", ["x", "y", "z"])
    points = data.get("points")
    edges = data.get("edges", [])
    if not isinstance(axes, list) or len(axes) != 3:
        raise ArtifactError("A spatial plot needs three axis labels.")
    if not isinstance(points, list) or not 1 <= len(points) <= 300:
        raise ArtifactError("A spatial plot supports one to three hundred points.")
    if not isinstance(edges, list) or len(edges) > 600:
        raise ArtifactError("A spatial plot supports up to six hundred edges.")
    result.update(axes=[clean(value, 80) for value in axes], points=[], edges=[])
    for item in points:
        if not isinstance(item, dict) or set(item) - {"x", "y", "z", "label", "group"}:
            raise ArtifactError("Unsupported spatial point fields.")
        result["points"].append({**{axis: number(item.get(axis)) for axis in ("x", "y", "z")},
                                 "label": clean(item.get("label", ""), 160), "group": clean(item.get("group", ""), 60)})
    seen = set()
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2 or any(type(index) is not int or not 0 <= index < len(points) for index in edge) or edge[0] == edge[1]:
            raise ArtifactError("Edges need two distinct valid point indices.")
        key = tuple(sorted(edge))
        if key in seen:
            raise ArtifactError("Use each spatial edge only once.")
        seen.add(key)
        result["edges"].append(edge)
    return result


def project_points(spec, yaw=35, pitch=25):
    """Orthographic projection with one scale for all axes, shared with the UI."""
    lows = [min(point[axis] for point in spec["points"]) for axis in ("x", "y", "z")]
    highs = [max(point[axis] for point in spec["points"]) for axis in ("x", "y", "z")]
    span = max([high - low for low, high in zip(lows, highs)] + [1e-9])
    yaw, pitch = math.radians(yaw), math.radians(pitch)
    def project(values):
        x, y, z = [(value - (low + high) / 2) / span for value, low, high in zip(values, lows, highs)]
        a, depth = x * math.cos(yaw) - z * math.sin(yaw), x * math.sin(yaw) + z * math.cos(yaw)
        b = y * math.cos(pitch) - depth * math.sin(pitch)
        return (320 + a * 260, 200 - b * 260)
    return [project([row[axis] for axis in ("x", "y", "z")]) for row in spec["points"]], project, lows, highs


def _payload(spec):
    return escape(json.dumps(spec, ensure_ascii=True, separators=(",", ":")), quote=True)


def _table(headers, rows):
    return '<details><summary>Inspect coordinate data</summary><div class="table-scroll"><table><thead><tr>' + ''.join('<th>' + escape(str(value)) + '</th>' for value in headers) + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + escape(str(value)) + '</td>' for value in row) + '</tr>' for row in rows) + '</tbody></table></div></details>'


def render_map(data):
    spec = validate_map(data)
    svg = ['<svg class="coordinate-map" viewBox="0 0 720 400" role="img" aria-label="Offline coordinate map"><title>' + escape(spec["title"]) + '</title>']
    for latitude in range(-90, 91, 30):
        y = 40 + (90 - latitude) * 320 / 180
        svg.append('<line x1="40" x2="680" y1="' + str(y) + '" y2="' + str(y) + '" class="spatial-grid"/>')
    for longitude in range(-180, 181, 60):
        x = 40 + (longitude + 180) * 640 / 360
        svg.append('<line y1="40" y2="360" x1="' + str(x) + '" x2="' + str(x) + '" class="spatial-grid"/>')
    for index, point in enumerate(spec["points"]):
        x, y = 40 + (point["longitude"] + 180) * 640 / 360, 40 + (90 - point["latitude"]) * 320 / 180
        svg.append('<circle cx="' + str(x) + '" cy="' + str(y) + '" r="5" class="spatial-point" data-point="' + str(index) + '"><title>' + escape(point["label"]) + '</title></circle>')
    svg.append('</svg>')
    return ('<section class="rich-card map-block" data-spec="' + _payload(spec) + '"><strong>' + escape(spec["title"]) + '</strong><p>' + escape(spec["description"]) + '</p><div class="spatial-controls"></div><div class="spatial-view">' + ''.join(svg) + '</div><output class="spatial-selection" aria-live="polite">Select a point to inspect its coordinates.</output>' +
            '<p class="caption">Offline longitude/latitude projection. No roads, map tiles, route service or live location inside APRIL. A selected coordinate can open an external map on request. Coordinates are supplied data; source links do not certify them.</p>' +
            _table(["Point", "Latitude", "Longitude", "Group"], [[p["label"], p["latitude"], p["longitude"], p["group"]] for p in spec["points"]]) + '</section>')


def render_plot3d(data):
    spec = validate_plot3d(data)
    points, project, lows, highs = project_points(spec)
    svg = ['<svg class="spatial-plot" viewBox="0 0 640 400" role="img" aria-label="Rotatable three-dimensional data projection"><title>' + escape(spec["title"]) + '</title>']
    origin = project(lows)
    for axis, label in enumerate(spec["axes"]):
        values = list(lows)
        values[axis] = highs[axis]
        tip = project(values)
        svg.append('<line x1="%g" y1="%g" x2="%g" y2="%g" class="spatial-axis"/>' % (*origin, *tip))
        svg.append('<text x="%g" y="%g" class="spatial-label">' % (tip[0] + 7, tip[1] - 7) + escape(label) + '</text>')
    for left, right in spec["edges"]:
        svg.append('<line x1="%g" y1="%g" x2="%g" y2="%g" class="spatial-edge"/>' % (*points[left], *points[right]))
    for index, (x, y) in enumerate(points):
        svg.append('<circle cx="%g" cy="%g" r="4" class="spatial-point" data-point="%d"><title>' % (x, y, index) + escape(spec["points"][index]["label"] or "Point " + str(index + 1)) + '</title></circle>')
    svg.append('</svg>')
    return ('<section class="rich-card plot3d-block" data-spec="' + _payload(spec) + '"><strong>' + escape(spec["title"]) + '</strong><p>' + escape(spec["description"]) + '</p><div class="spatial-controls"></div><div class="spatial-view">' + ''.join(svg) + '</div><output class="spatial-selection" aria-live="polite">Select a point to inspect its coordinates.</output><p class="caption">Orthographic 3-D projection with equal scale on all three axes. Rotation changes only the view; data stays local.</p>' +
            _table(["Point", *spec["axes"], "Group"], [[p["label"] or str(i + 1), p["x"], p["y"], p["z"], p["group"]] for i, p in enumerate(spec["points"])]) + '</section>')
