"""Strict data-only views for hourly forecasts, reference rates and standings."""
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from html import escape

from artifacts import ArtifactError
from information_components import _list, _number, _object, _receipt, _start, _text, _weather_code, source, timestamp


def render_hourly(data):
    result = _start(data, "information-hourly", {"location", "source", "units", "hours"})
    checked = timestamp(source(data["source"])["checked_at"])
    units = _object(data["units"], {"temperature", "wind", "precipitation"})
    if units not in ({"temperature": "°C", "wind": "km/h", "precipitation": "mm"}, {"temperature": "°F", "wind": "mph", "precipitation": "inch"}):
        raise ArtifactError("Use a consistent metric or imperial weather unit set.")
    result += '<p>' + escape(_text(data["location"], 220)) + '</p><p class="caption">Hourly numerical-model forecast · UTC times. Forecasts can change.</p>'
    rows = _list(data["hours"], 48)
    seen = []
    temperatures = []
    body = '<div class="information-table"><table><caption>Hourly forecast · UTC</caption><thead><tr><th scope="col">Time</th><th scope="col">Conditions</th><th scope="col">Temperature</th><th scope="col">Humidity</th><th scope="col">Wind</th><th scope="col">Precipitation</th><th scope="col">Chance</th></tr></thead><tbody>'
    for row in rows:
        _object(row, {"time", "temperature", "humidity", "wind_speed", "precipitation", "precipitation_probability", "code"})
        at = timestamp(row["time"], future=True)
        if at.minute or at.second or seen and at != seen[-1] + timedelta(hours=1):
            raise ArtifactError("Hourly forecasts must use consecutive ordered UTC hours.")
        if not seen and abs((at - checked.replace(minute=0, second=0, microsecond=0)).total_seconds()) > 3600:
            raise ArtifactError("An hourly forecast must begin at the source-check hour.")
        seen.append(at)
        temperature = _number(row["temperature"], -150, 150)
        humidity = _number(row["humidity"], 0, 100)
        wind = _number(row["wind_speed"], 0, 1000)
        rain = _number(row["precipitation"], 0, 3000)
        chance = _number(row["precipitation_probability"], 0, 100)
        temperatures.append(temperature)
        body += '<tr><th scope="row">' + at.strftime("%m-%d %H:%M") + '</th><td>' + _weather_code(row["code"]) + '</td><td>' + escape(f'{temperature:g} {units["temperature"]}') + '</td><td>' + f'{humidity:g}%' + '</td><td>' + escape(f'{wind:g} {units["wind"]}') + '</td><td>' + escape(f'{rain:g} {units["precipitation"]}') + '</td><td>' + f'{chance:g}%' + '</td></tr>'
    # Geometry is generated from validated numbers. The WebView receives no code
    # or remote URL and the complete values remain available in the table.
    low, high = min(temperatures), max(temperatures)
    spread = max(1, high - low)
    points = " ".join(f'{24 + i * 552 / max(1, len(rows) - 1):.2f},{140 - (v - low) * 105 / spread:.2f}' for i, v in enumerate(temperatures))
    result += '<details class="information-chart"><summary>Temperature trend</summary><svg role="img" aria-label="Hourly temperature trend; exact values in the table" viewBox="0 0 600 170"><text x="24" y="20">' + escape(f'{low:g}–{high:g} {units["temperature"]}') + '</text><polyline fill="none" stroke="currentColor" stroke-width="3" points="' + points + '"/><text x="24" y="164">' + seen[0].strftime("%m-%d %H:%M") + '</text><text x="576" y="164" text-anchor="end">' + seen[-1].strftime("%m-%d %H:%M UTC") + '</text></svg></details>'
    return result + body + '</tbody></table></div>' + _receipt(data["source"], 3) + '</section>'


def _decimal(value):
    if not isinstance(value, str) or len(value) > 80 or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        raise ArtifactError("Reference conversion values must be ordinary nonnegative decimal strings.")
    result = Decimal(value)
    if result > Decimal("1e30"):
        raise ArtifactError("Reference conversion exceeds its display bounds.")
    return result


def render_rates(data):
    result = _start(data, "information-rates", {"amount", "base", "quote", "rate", "converted", "date", "source"})
    amount, rate, converted = (_decimal(data[key]) for key in ("amount", "rate", "converted"))
    if rate <= 0:
        raise ArtifactError("Reference exchange rates must be positive.")
    if any(not isinstance(data[key], str) or not re.fullmatch(r"[A-Z]{3}", data[key]) for key in ("base", "quote")) or data["base"] == data["quote"]:
        raise ArtifactError("A currency conversion needs two distinct currency codes.")
    with localcontext() as context:
        context.prec = 100
        if amount * rate != converted:
            raise ArtifactError("The converted amount does not match the displayed reference rate.")
    checked = timestamp(source(data["source"])["checked_at"])
    if not isinstance(data["date"], str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", data["date"]):
        raise ArtifactError("Reference rates need an ISO date.")
    effective = date.fromisoformat(data["date"])
    if effective > checked.date():
        raise ArtifactError("A reference rate cannot postdate its source check.")
    result += '<p class="information-value">' + escape(data["amount"] + ' ' + data["base"] + ' = ' + data["converted"] + ' ' + data["quote"]) + '</p>'
    result += '<p>1 ' + data["base"] + ' = ' + escape(data["rate"]) + ' ' + data["quote"] + '</p><p class="caption">Reference date ' + effective.isoformat() + '. Daily reference; fees, spreads and intraday moves are excluded.</p>'
    if (checked.date() - effective).days > 7:
        result += '<p class="caption is-stale">The reference date is more than seven days before this source check.</p>'
    return result + _receipt(data["source"], 24) + '</section>'


def render_standings(data):
    result = _start(data, "information-standings", {"source", "rows"})
    source(data["source"])
    result += '<p class="caption">Provider standings at source check. Points deductions and tie breakers follow the provider; no automatic refresh.</p><div class="information-table"><table><caption>Overall standings</caption><thead><tr>'
    labels = [("position", "Pos"), ("team", "Team"), ("played", "P"), ("won", "W"), ("drawn", "D"), ("lost", "L"), ("goals_for", "GF"), ("goals_against", "GA"), ("goal_difference", "GD"), ("points", "Pts")]
    result += ''.join('<th scope="col">' + label + '</th>' for _, label in labels) + '</tr></thead><tbody>'
    previous, teams = 0, set()
    for row in _list(data["rows"], 32):
        _object(row, {key for key, _ in labels})
        team = _text(row["team"], 180)
        if team in teams:
            raise ArtifactError("A standings table cannot repeat a team.")
        teams.add(team)
        for key, _ in labels:
            if key == "team":
                continue
            if type(row[key]) is not int or not (-1000 if key in {"points", "goal_difference"} else 0) <= row[key] <= 100000:
                raise ArtifactError("Standings values must be bounded whole numbers.")
        if not previous < row["position"] <= 32:
            raise ArtifactError("Standings positions must be ordered and distinct.")
        previous = row["position"]
        if row["played"] != row["won"] + row["drawn"] + row["lost"] or row["goal_difference"] != row["goals_for"] - row["goals_against"]:
            raise ArtifactError("The provider standings contain inconsistent totals.")
        result += '<tr>' + ''.join(('<th scope="row">' + escape(team) + '</th>') if key == "team" else '<td>' + str(row[key]) + '</td>' for key, _ in labels) + '</tr>'
    return result + '</tbody></table></div>' + _receipt(data["source"], 24) + '</section>'


RENDERERS = {"april-hourly": render_hourly, "april-rates": render_rates, "april-standings": render_standings}
