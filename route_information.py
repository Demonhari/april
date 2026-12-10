"""Validated route snapshots and an offline, trusted SVG route overview.

Only fixed native code creates markup. Provider directions are escaped text;
geometry is bounded numeric data. The view never loads map tiles or scripts.
"""
import math
from html import escape

from artifacts import ArtifactError
from information_components import _object, _text, _number, _receipt, _start

PROFILES = {"driving-car": "Driving", "foot-walking": "Walking", "cycling-regular": "Cycling"}


def coordinates(value, maximum=20000):
    if not isinstance(value, list) or not 2 <= len(value) <= maximum:
        raise ArtifactError("A route needs a bounded list of longitude/latitude coordinate pairs.")
    result = []
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            raise ArtifactError("Route coordinates must be longitude/latitude pairs.")
        result.append([_number(point[0], -180, 180), _number(point[1], -90, 90)])
    return result


def stops(value):
    if not isinstance(value, list) or not 2 <= len(value) <= 5:
        raise ArtifactError("Choose two to five explicit stops in travel order.")
    result = []
    for row in value:
        _object(row, {"name", "latitude", "longitude"})
        result.append({"name": _text(row["name"], 120), "latitude": _number(row["latitude"], -90, 90),
                       "longitude": _number(row["longitude"], -180, 180)})
    return result


def _plot(points, waypoints):
    # Unwrap longitude for routes crossing the date line. Preserve the same
    # projection and scale in both axes; this is a schematic, not navigation.
    unwrapped, previous = [], points[0][0]
    for lon, lat in points:
        lon += 360 * round((previous - lon) / 360)
        unwrapped.append((lon, lat)); previous = lon
    scale = max(.01, math.cos(math.radians(sum(lat for _, lat in unwrapped) / len(unwrapped))))
    projected = [(lon * scale, -lat) for lon, lat in unwrapped]
    x0, x1 = min(p[0] for p in projected), max(p[0] for p in projected)
    y0, y1 = min(p[1] for p in projected), max(p[1] for p in projected)
    unit = min(540 / max(x1 - x0, .00001), 220 / max(y1 - y0, .00001))
    offset_x, offset_y = 300 - (x0 + x1) * unit / 2, 140 - (y0 + y1) * unit / 2
    pixels = [(x * unit + offset_x, y * unit + offset_y) for x, y in projected]
    path = " ".join(f"{x:.3f},{y:.3f}" for x, y in pixels)
    result = '<div class="information-coordinate-overview"><svg viewBox="0 0 600 280" role="img" aria-label="Retrieved route geometry; schematic overview" style="width:100%;height:280px;overflow:hidden;background:var(--surface-2,#f4f5f6)">'
    result += '<polyline points="' + path + '" fill="none" stroke="#437cf5" stroke-width="3" vector-effect="non-scaling-stroke"/>'
    for index, point in enumerate(waypoints):
        x, y = pixels[point]
        result += f'<circle cx="{x:.3f}" cy="{y:.3f}" r="8" fill="#174db4"/><text x="{x:.3f}" y="{y + 4:.3f}" text-anchor="middle" font-size="11" fill="white">{index + 1}</text>'
    result += '</svg><div class="section-row">'
    for action, label in (("in", "Zoom in"), ("out", "Zoom out"), ("left", "Left"), ("right", "Right"), ("up", "Up"), ("down", "Down"), ("reset", "Reset view")):
        result += '<button type="button" data-coordinate-action="' + action + '">' + label + '</button>'
    return result + '</div></div>'


def render_route(data):
    required = {"profile", "stops", "geometry", "waypoints", "distance_m", "duration_s", "steps", "omitted_steps", "geometry_simplified", "source"}
    result = _start(data, "information-route", required)
    if not isinstance(data["profile"], str) or data["profile"] not in PROFILES:
        raise ArtifactError("Choose a supported route profile.")
    selected = stops(data["stops"])
    points = coordinates(data["geometry"], 500)
    waypoints = data["waypoints"]
    if (not isinstance(waypoints, list) or len(waypoints) != len(selected)
            or any(type(i) is not int or not 0 <= i < len(points) for i in waypoints)
            or waypoints != sorted(waypoints) or waypoints[0] != 0 or waypoints[-1] != len(points) - 1):
        raise ArtifactError("Route stop indices must match the returned geometry.")
    distance, duration = _number(data["distance_m"], 0, 1e8), _number(data["duration_s"], 0, 1e8)
    steps, omitted = data["steps"], data["omitted_steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 120 or type(omitted) is not int or not 0 <= omitted <= 2000:
        raise ArtifactError("Route instructions exceed the supported limits.")
    if type(data["geometry_simplified"]) is not bool:
        raise ArtifactError("Route geometry needs a simplification disclosure.")
    result += '<p class="information-value">' + PROFILES[data["profile"]] + f' · {distance / 1000:,.2f} km · {duration / 60:,.1f} min estimated</p>'
    result += '<p class="caption">Calculated route snapshot. Duration excludes live traffic and current disruptions. Check access, conditions and suitability before travel. No location tracking or turn-by-turn navigation.</p>'
    result += _plot(points, waypoints) + '<ol>'
    for row in selected:
        result += '<li>' + escape(row["name"]) + f' <span class="caption">requested {row["latitude"]:.5f}, {row["longitude"]:.5f}</span></li>'
    result += '</ol><p class="caption">Numbered markers show provider-snapped stops. The schematic has no base map'
    result += ' and simplified geometry' if data["geometry_simplified"] else ''
    result += '.</p><details><summary>Route instructions</summary><ol>'
    for step in steps:
        _object(step, {"instruction", "distance_m", "duration_s"})
        text = _text(step["instruction"], 600)
        length, seconds = _number(step["distance_m"], 0, 1e8), _number(step["duration_s"], 0, 1e8)
        result += '<li>' + escape(text) + f' <span class="caption">{length:,.0f} m · {seconds / 60:,.1f} min</span></li>'
    result += '</ol>'
    if omitted:
        result += '<p class="caption">' + str(omitted) + ' further instructions omitted from this bounded preview.</p>'
    return result + '</details>' + _receipt(data["source"], 1) + '</section>'
