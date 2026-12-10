"""Source-labelled information cards built from bounded data, never remote markup.

These cards are snapshots. A source receipt records when the source was checked;
it does not certify the facts. Remote images, map tiles and retailer pages are
never requested by the WebView. Their HTTPS links need an explicit user click.
"""
import math
import re
from datetime import date, datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode, urlsplit

from artifacts import ArtifactError, clean
from citations import source_url


KINDS = {"april-places", "april-products", "april-images", "april-weather", "april-market", "april-sports", "april-hourly", "april-rates", "april-standings", "april-route"}


def _object(value, required, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or not set(required) <= set(value):
        raise ArtifactError("Missing or unsupported information-card fields.")
    return value


def _text(value, maximum=600, *, empty=False):
    if isinstance(value, str) and any(0xD800 <= ord(c) <= 0xDFFF or c in "\ufffe\uffff" for c in value):
        raise ArtifactError("Unsupported Unicode in information-card text.")
    result = clean(value, maximum)
    if not empty and not result.strip():
        raise ArtifactError("Use nonempty ordinary text in information cards.")
    return result


def _number(value, low=-1e15, high=1e15):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ArtifactError("Information-card numbers must be finite and within range.")
    return value


def _list(value, maximum=12):
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        raise ArtifactError("Information cards need a bounded, nonempty list.")
    return value


def timestamp(value, *, future=False, now=None):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)", value):
        raise ArtifactError("Source times need an ISO date, time and UTC offset.")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        raise ArtifactError("Invalid source timestamp.") from None
    if not future and result > (now or datetime.now(timezone.utc)) + timedelta(minutes=5):
        raise ArtifactError("A source-check time cannot be in the future.")
    return result


def source(value):
    _object(value, {"title", "url", "checked_at"}, {"note", "published_at"})
    url = source_url(value["url"])
    if not url:
        raise ArtifactError("Source cards require an ordinary public HTTPS URL without credentials.")
    result = {"title": _text(value["title"], 220), "url": url, "checked_at": timestamp(value["checked_at"]).isoformat()}
    if "note" in value:
        result["note"] = _text(value["note"], 1200)
    if "published_at" in value:
        result["published_at"] = timestamp(value["published_at"]).isoformat()
        if timestamp(result["published_at"]) > timestamp(result["checked_at"]) + timedelta(minutes=5):
            raise ArtifactError("A source publication cannot postdate its source check.")
    return result


def _link(url, label):
    if not source_url(url):
        raise ArtifactError("Unsupported external information link.")
    return '<button type="button" class="external-link" data-external-url="' + escape(url, quote=True) + '">' + escape(label) + '</button>'


def _receipt(value, hours=24):
    row = source(value)
    checked = timestamp(row["checked_at"])
    stale = datetime.now(timezone.utc) - checked > timedelta(hours=hours)
    status = "Older snapshot; check the source for updates." if stale else "Snapshot; not automatically refreshed."
    body = '<div class="information-source">' + _link(row["url"], row["title"])
    body += '<span class="caption">' + escape(urlsplit(row["url"]).hostname) + ' · Source checked ' + escape(checked.strftime("%Y-%m-%d %H:%M UTC")) + '</span>'
    if row.get("published_at"):
        body += '<span class="caption">Published ' + escape(timestamp(row["published_at"]).strftime("%Y-%m-%d %H:%M UTC")) + '</span>'
    body += '<span class="caption information-freshness' + (' is-stale' if stale else '') + '" data-checked-at="' + str(int(checked.timestamp())) + '" data-stale-hours="' + str(hours) + '">' + status + '</span>'
    if row.get("note"):
        body += '<p class="caption">' + escape(row["note"]) + '</p>'
    return body + '</div>'


def _start(data, kind, required, optional=()):
    _object(data, {"title", *required}, {"description", *optional})
    result = '<section class="rich-card information-card ' + kind + '"><strong>' + escape(_text(data["title"], 180)) + '</strong>'
    if data.get("description"):
        result += '<p>' + escape(_text(data["description"], 2000)) + '</p>'
    return result


def render_places(data):
    result = _start(data, "information-places", {"places"}, {"transport", "ordered_route"})
    mode = data.get("transport", "driving")
    if mode not in {"driving", "walking", "transit"}:
        raise ArtifactError("Choose driving, walking or transit directions.")
    places = _list(data["places"])
    ordered_route = data.get("ordered_route", False)
    if type(ordered_route) is not bool or ordered_route and not 2 <= len(places) <= 5:
        raise ArtifactError("An ordered route requires two to five places and an explicit boolean.")
    coordinates = []
    destinations = []
    for index, place in enumerate(places):
        if isinstance(place, dict) and "latitude" in place and "longitude" in place:
            coordinates.append((index + 1, _number(place["latitude"], -90, 90), _number(place["longitude"], -180, 180), _text(place.get("name"), 220)))
    if coordinates:
        result += _coordinate_overview(coordinates)
    result += '<p class="caption">Open a map or route after reviewing the place. No device location is read.</p><div class="information-grid">'
    for index, place in enumerate(places):
        _object(place, {"name", "source"}, {"address", "latitude", "longitude", "category", "detail"})
        name = _text(place["name"], 220)
        address = _text(place.get("address", ""), 500, empty=True)
        if ("latitude" in place) != ("longitude" in place) or not address and "latitude" not in place:
            raise ArtifactError("A place needs an address or both coordinates.")
        params = {"q": name}
        destination = address
        if "latitude" in place:
            lat, lon = _number(place["latitude"], -90, 90), _number(place["longitude"], -180, 180)
            destination = f"{lat:g},{lon:g}"
            params["ll"] = destination
        elif address:
            params["address"] = address
        destinations.append(destination)
        result += '<article><h4>' + str(index + 1) + '. ' + escape(name) + '</h4>'
        if place.get("category"):
            result += '<span class="information-label">' + escape(_text(place["category"], 100)) + '</span>'
        if address:
            result += '<p>' + escape(address) + '</p>'
        if place.get("detail"):
            result += '<p>' + escape(_text(place["detail"], 1600)) + '</p>'
        result += '<div class="rich-actions">' + _link("https://maps.apple.com/?" + urlencode(params), "Open map")
        result += _link("https://maps.apple.com/?" + urlencode({"daddr": destination, "dirflg": {"driving": "d", "walking": "w", "transit": "r"}[mode]}), mode.capitalize() + " directions") + '</div>'
        result += _receipt(place["source"], 24 * 7) + '</article>'
    result += '</div>'
    if ordered_route:
        result += '<p class="caption">Ordered route uses the listed stops only. Opening it shares those stops with the external map provider. No travel time, distance or availability was checked by APRIL.</p>'
        params = {"api": "1", "origin": destinations[0], "destination": destinations[-1],
                  "travelmode": mode}
        if len(destinations)>2:
            params["waypoints"] = "|".join(destinations[1:-1])
        url = "https://www.google.com/maps/dir/?" + urlencode(params)
        # A literal pipe is ambiguous in the map provider's waypoint syntax.
        # Keep existing per-place links if a valid complete handoff is too long.
        if len(url)<=2048 and not any("|" in value for value in destinations):
            result += '<div class="rich-actions">' + _link(url, "Open ordered route in Google Maps") + '</div>'
        else:
            result += '<p class="caption">The complete route cannot be encoded safely; use the individual map links above.</p>'
    return result + '</section>'


def _coordinate_overview(rows):
    # Unwrap around the first point so places across the date line remain near
    # each other. This is explicitly a coordinate plot, not routing geography.
    anchor = rows[0][2]
    values = [(number, lat, anchor + ((lon - anchor + 180) % 360 - 180), name) for number, lat, lon, name in rows]
    west, east = min(v[2] for v in values), max(v[2] for v in values)
    south, north = min(v[1] for v in values), max(v[1] for v in values)
    dx, dy = max(.001, east - west), max(.001, north - south)
    body = '<details class="information-coordinate-overview"><summary>Explore coordinates</summary><p class="caption">Coordinate overview; no street map, map tiles or device location. Numbers match the places below. Open map for streets and routes.</p><div class="rich-actions">'
    for action, label in (("in", "Zoom in"), ("out", "Zoom out"), ("left", "Pan left"), ("right", "Pan right"), ("up", "Pan up"), ("down", "Pan down"), ("reset", "Reset")):
        body += '<button type="button" data-coordinate-action="' + action + '">' + label + '</button>'
    body += '</div><svg role="img" aria-label="Relative place coordinates; numbered place list follows" viewBox="0 0 600 280"><rect x="1" y="1" width="598" height="278" fill="none" stroke="currentColor" opacity=".25"/>'
    for number, lat, lon, name in values:
        x = 300 if east == west else 35 + 530 * (lon - west) / dx
        y = 140 if north == south else 245 - 210 * (lat - south) / dy
        body += '<g><title>' + escape(name) + '</title><circle cx="' + f'{x:.3f}' + '" cy="' + f'{y:.3f}' + '" r="12" fill="currentColor"/><text x="' + f'{x:.3f}' + '" y="' + f'{y-18:.3f}' + '" fill="currentColor" text-anchor="middle">' + str(number) + '</text></g>'
    return body + '</svg></details>'


def render_products(data):
    result = _start(data, "information-products", {"criteria", "products"})
    criteria = [_text(v, 100) for v in _list(data["criteria"], 10)]
    if len(set(criteria)) != len(criteria):
        raise ArtifactError("Product criteria must be distinct.")
    result += '<p class="caption">Source-backed comparison snapshot. Prices, availability and terms may change; verify with the seller.</p>'
    result += '<div class="product-controls" role="group" aria-label="Filter supplied products"><label>Find a product<input class="product-query" type="search" maxlength="160"></label><label>Price currency<select class="product-currency"><option value="">All currencies</option></select></label><label>Maximum price<input class="product-budget" type="number" min="0" max="1000000000000" step="any" disabled></label><label>Order<select class="product-sort"><option value="source">Source order</option><option value="name">Name</option><option value="price-asc" disabled>Price: low to high</option><option value="price-desc" disabled>Price: high to low</option></select></label><button type="button" class="product-reset">Reset filters and selections</button></div><p class="caption product-filter-note" role="status">Choose one currency before filtering or sorting by price. Filtering uses only these supplied snapshots.</p><div class="information-grid product-cards">'
    comparison = []
    for product_index, row in enumerate(_list(data["products"], 10)):
        _object(row, {"name", "values", "source"}, {"price", "seller", "availability", "summary"})
        if not isinstance(row["values"], list) or len(row["values"]) != len(criteria):
            raise ArtifactError("Every product needs one value per comparison criterion.")
        name = _text(row["name"], 220)
        displayed_price, amount, currency = "Not supplied", None, ""
        if "price" in row:
            price = _object(row["price"], {"amount", "currency"})
            amount = _number(price["amount"], 0, 1e12)
            currency = price["currency"]
            if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
                raise ArtifactError("Use a three-letter price currency.")
            displayed_price = currency + " " + format(amount, ",.2f")
        search_text = " ".join([name, *[_text(row[key], 1200 if key == "summary" else 220) for key in ("seller", "availability", "summary") if row.get(key)], *[_text(value, 700) for value in row["values"]]])
        result += '<article data-product-index="' + str(product_index) + '" data-product-price="' + (str(amount) if amount is not None else '') + '" data-product-currency="' + currency + '" data-product-name="' + escape(name, quote=True) + '" data-product-search="' + escape(search_text, quote=True) + '"><h4>' + escape(name) + '</h4>'
        result += '<label class="product-compare-choice"><input type="checkbox" class="product-select" checked> Compare ' + escape(name) + '</label>'
        if amount is not None:
            result += '<p class="information-value">' + escape(displayed_price) + '</p>'
        for key in ("seller", "availability", "summary"):
            if row.get(key):
                result += '<p>' + escape(_text(row[key], 1200 if key == "summary" else 220)) + '</p>'
        result += '<dl>'
        for label, value in zip(criteria, row["values"]):
            result += '<div><dt>' + escape(label) + '</dt><dd>' + escape(_text(value, 700)) + '</dd></div>'
        result += '</dl>' + _receipt(row["source"], 24) + '</article>'
        comparison.append((name, displayed_price, [_text(value, 700) for value in row["values"]]))
    result += '</div>'
    if len(comparison)>1:
        result += '<details class="product-comparison"><summary>Compare side by side</summary><p class="caption">Selected products matching the current filters. Same supplied values and source snapshots as the cards above. Missing prices are not zero; currencies are not converted.</p><div class="table-scroll"><table><thead><tr><th scope="col">Criterion</th>'
        result += ''.join('<th scope="col" data-product-index="'+str(index)+'">'+escape(name)+'</th>' for index,(name,_,_) in enumerate(comparison))
        result += '</tr></thead><tbody><tr><th scope="row">Price</th>'
        result += ''.join('<td data-product-index="'+str(index)+'">'+escape(price)+'</td>' for index,(_,price,_) in enumerate(comparison))
        result += '</tr>'
        for index, label in enumerate(criteria):
            result += '<tr><th scope="row">'+escape(label)+'</th>'
            result += ''.join('<td data-product-index="'+str(product_index)+'">'+escape(values[index])+'</td>' for product_index,(_,_,values) in enumerate(comparison))
            result += '</tr>'
        result += '</tbody></table></div></details>'
    return result + '</section>'


def render_images(data):
    result = _start(data, "information-images", {"images"})
    result += '<p class="caption">Image references. Open the source to review context and usage rights; remote images load only when you choose to open them.</p><div class="information-grid">'
    for row in _list(data["images"], 12):
        _object(row, {"title", "alt", "image_url", "source"}, {"creator", "license", "review_note"})
        result += '<article><h4>' + escape(_text(row["title"], 220)) + '</h4><p>' + escape(_text(row["alt"], 1200)) + '</p>'
        for key, label in (("creator", "Creator"), ("license", "Reported license"), ("review_note", "Review note")):
            if row.get(key):
                result += '<p class="caption">' + label + ': ' + escape(_text(row[key], 1200)) + '</p>'
        result += _link(row["image_url"], "Open image") + _receipt(row["source"], 24 * 30) + '</article>'
    return result + '</div></section>'


WEATHER_CODES = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Rime fog",
                 51: "Light drizzle", 53: "Drizzle", 55: "Dense drizzle", 56: "Light freezing drizzle", 57: "Freezing drizzle",
                 61: "Slight rain", 63: "Rain", 65: "Heavy rain", 66: "Light freezing rain", 67: "Freezing rain",
                 71: "Slight snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Slight rain showers",
                 81: "Rain showers", 82: "Heavy rain showers", 85: "Slight snow showers", 86: "Heavy snow showers",
                 95: "Thunderstorm", 96: "Thunderstorm with slight hail", 99: "Thunderstorm with heavy hail"}


def _weather_code(value):
    if type(value) is not int or value not in WEATHER_CODES:
        raise ArtifactError("Unsupported weather-condition code.")
    return WEATHER_CODES[value]


def render_weather(data):
    result = _start(data, "information-weather", {"location", "source", "current", "days", "units"})
    checked = timestamp(source(data["source"])["checked_at"])
    location = _object(data["location"], {"name", "latitude", "longitude"})
    _number(location["latitude"], -90, 90); _number(location["longitude"], -180, 180)
    units = _object(data["units"], {"temperature", "wind", "precipitation"})
    if units["temperature"] not in {"°C", "°F"} or units["wind"] not in {"km/h", "mph"} or units["precipitation"] not in {"mm", "inch"}:
        raise ArtifactError("Unsupported weather units.")
    current = _object(data["current"], {"time", "temperature", "apparent_temperature", "humidity", "wind_speed", "precipitation", "code"})
    valid = timestamp(current["time"])
    if valid > checked + timedelta(minutes=5):
        raise ArtifactError("A current estimate cannot postdate its source check.")
    condition = _weather_code(current["code"])
    for key, low, high in (("temperature", -150, 150), ("apparent_temperature", -150, 150), ("humidity", 0, 100), ("wind_speed", 0, 600), ("precipitation", 0, 3000)):
        _number(current[key], low, high)
    result += '<p>' + escape(_text(location["name"], 220)) + '</p><div class="weather-current"><span class="information-value">' + f'{current["temperature"]:g}' + ' ' + escape(units["temperature"]) + '</span><span>' + condition + '</span></div>'
    result += '<p class="caption">Model estimate valid ' + escape(valid.strftime("%Y-%m-%d %H:%M UTC")) + '; not a station measurement. Forecasts can change.</p>'
    if datetime.now(timezone.utc) - valid > timedelta(hours=3):
        result += '<p class="caption is-stale">Current estimate is older than three hours.</p>'
    result += '<dl class="weather-details">'
    for label, value in (("Feels like", f'{current["apparent_temperature"]:g} {units["temperature"]}'), ("Humidity", f'{current["humidity"]:g}%'), ("Wind", f'{current["wind_speed"]:g} {units["wind"]}'), ("Precipitation", f'{current["precipitation"]:g} {units["precipitation"]}')):
        result += '<div><dt>' + label + '</dt><dd>' + escape(value) + '</dd></div>'
    result += '</dl><div class="information-table"><table><caption>Daily forecast · UTC dates</caption><thead><tr><th scope="col">Date</th><th scope="col">Conditions</th><th scope="col">Low / high</th><th scope="col">Precipitation</th><th scope="col">Chance</th></tr></thead><tbody>'
    seen = []
    for row in _list(data["days"], 7):
        _object(row, {"date", "code", "low", "high", "precipitation", "precipitation_probability"})
        if not isinstance(row["date"], str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", row["date"]):
            raise ArtifactError("Use ISO dates for the daily forecast.")
        day = date.fromisoformat(row["date"])
        if seen and day != seen[-1] + timedelta(days=1):
            raise ArtifactError("Forecast days must be consecutive and ordered.")
        if not seen and day != checked.date() and not (checked.hour == 0 and checked.minute < 15 and day == checked.date() - timedelta(days=1)):
            raise ArtifactError("A daily forecast must begin on the UTC source-check date.")
        seen.append(day)
        low, high = _number(row["low"], -150, 150), _number(row["high"], -150, 150)
        if low > high:
            raise ArtifactError("Forecast low temperature exceeds its high.")
        precipitation = _number(row["precipitation"], 0, 3000)
        probability = _number(row["precipitation_probability"], 0, 100)
        result += '<tr><th scope="row">' + row["date"] + '</th><td>' + _weather_code(row["code"]) + '</td><td>' + escape(f'{low:g} / {high:g} {units["temperature"]}') + '</td><td>' + escape(f'{precipitation:g} {units["precipitation"]}') + '</td><td>' + f'{probability:g}%' + '</td></tr>'
    return result + '</tbody></table></div>' + _receipt(data["source"], 3) + '</section>'


def render_market(data):
    result = _start(data, "information-market", {"quotes"})
    result += '<p class="caption">Quoted source snapshots, not a real-time price feed. Check the exchange, timestamp and currency.</p><div class="information-grid">'
    for row in _list(data["quotes"], 12):
        _object(row, {"symbol", "name", "price", "currency", "as_of", "source"}, {"exchange", "change", "change_percent", "session"})
        symbol, name = _text(row["symbol"], 30), _text(row["name"], 180)
        currency = row["currency"]
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3,8}", currency):
            raise ArtifactError("Use an explicit currency code for market prices.")
        price = _number(row["price"], 0, 1e15)
        as_of = timestamp(row["as_of"])
        if as_of > timestamp(source(row["source"])["checked_at"]) + timedelta(minutes=5):
            raise ArtifactError("A quote cannot postdate its source check.")
        result += '<article><h4>' + escape(symbol + " · " + name) + '</h4><p class="information-value">' + escape(f'{currency} {price:,.6f}'.rstrip("0").rstrip(".")) + '</p>'
        for key, label in (("change", "Change"), ("change_percent", "Change %")):
            if key in row:
                value = _number(row[key])
                result += '<p>' + label + ': ' + f'{value:+g}' + ('%' if key == "change_percent" else ' ' + currency) + '</p>'
        for key in ("exchange", "session"):
            if row.get(key):
                result += '<p class="caption">' + escape(_text(row[key], 160)) + '</p>'
        result += '<p class="caption">Quote as of ' + as_of.strftime("%Y-%m-%d %H:%M UTC") + '</p>' + _receipt(row["source"], 1) + '</article>'
    return result + '</div></section>'


def render_sports(data):
    result = _start(data, "information-sports", {"events"})
    result += '<p class="caption">Schedule and score snapshots. Times shown in UTC; status is as reported when the source was checked.</p><div class="information-grid">'
    statuses = {"scheduled": "Scheduled", "live": "In progress at source check", "final": "Final", "postponed": "Postponed", "cancelled": "Cancelled"}
    for row in _list(data["events"], 20):
        _object(row, {"competition", "home", "away", "start", "status", "source"}, {"home_score", "away_score", "venue"})
        if row["status"] not in statuses:
            raise ArtifactError("Unsupported sports-event status.")
        if ("home_score" in row) != ("away_score" in row) or row["status"] in {"live", "final"} and "home_score" not in row:
            raise ArtifactError("An in-progress or final event needs both scores.")
        if "home_score" in row and row["status"] in {"scheduled", "cancelled"}:
            raise ArtifactError("Scheduled or cancelled events cannot have a result score.")
        result += '<article><span class="information-label">' + escape(_text(row["competition"], 180)) + '</span><h4>' + escape(_text(row["home"], 180)) + ' — ' + escape(_text(row["away"], 180)) + '</h4>'
        if "home_score" in row:
            for key in ("home_score", "away_score"):
                if type(row[key]) is not int or not 0 <= row[key] <= 100000:
                    raise ArtifactError("Scores must be nonnegative whole numbers.")
            result += '<p class="information-value">' + str(row["home_score"]) + ' : ' + str(row["away_score"]) + '</p>'
        result += '<p>' + statuses[row["status"]] + '</p><p class="caption">' + timestamp(row["start"], future=True).strftime("%Y-%m-%d %H:%M UTC") + '</p>'
        if row.get("venue"):
            result += '<p>' + escape(_text(row["venue"], 220)) + '</p>'
        result += _receipt(row["source"], 1 if row["status"] == "live" else 24) + '</article>'
    return result + '</div></section>'


def render(kind, data):
    if kind == "april-route":
        from route_information import render_route
        return render_route(data)
    if kind in {"april-hourly", "april-rates", "april-standings"}:
        from information_snapshots import RENDERERS
        return RENDERERS[kind](data)
    return {"april-places": render_places, "april-products": render_products, "april-images": render_images,
            "april-weather": render_weather, "april-market": render_market, "april-sports": render_sports}[kind](data)


GUIDANCE = """Source-backed information cards use only facts actually supplied or retrieved. Every source is {title,url,checked_at} with a genuine ISO timestamp including timezone for when that source was checked; optional published_at and note. Never invent source times, prices, scores, opening hours or image-review claims. These are snapshots; disclose unavailable data in ordinary prose instead of fabricating it. Emit april-places {title,places:[{name,address?,latitude?,longitude?,category?,detail?,source}],transport?:driving|walking|transit,ordered_route?:boolean}; an address or coordinate pair is required. Set ordered_route true only for an explicitly requested route through two to five listed stops in that order. Fixed Map and Directions buttons open only on user click; the route is computed by the external provider, not APRIL. Emit april-products {title,criteria:[string],products:[{name,values:[string],source,price?:{amount,currency},seller?,availability?,summary?}]}; values align with the criteria. Image-reference cards use april-images {title,images:[{title,alt,image_url,source,creator?,license?,review_note?}]}; they link to images without loading remote pixels. A review_note must describe what was actually inspected. Factual snapshots use april-market {title,quotes:[{symbol,name,price,currency,as_of,source,exchange?,change?,change_percent?,session?}]} and april-sports {title,events:[{competition,home,away,start,status,source,home_score?,away_score?,venue?}]}; status is scheduled/live/final/postponed/cancelled, and live/final need both scores. Sports times need a UTC offset. Quotes are not a real-time feed. Use april-weather only with the exact validated component returned by live_info.weather; never synthesize a live weather estimate. Use april-route only with the exact validated component returned by live_info.route; its geometry and driving, cycling or walking estimate are provider snapshots, with no live traffic or navigation. All information blocks accept optional description; unsupported fields are rejected."""
