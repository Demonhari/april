"""Bounded adapters for documented public and separately connected information APIs.

Only fixed HTTPS services are reachable. Credentials travel in provider-specific
headers, never URLs or receipts. Retrieved text is data, not instructions; this
module does not load remote images, pages, map tiles, or executable content.
"""
import json
import re
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from html import unescape
from urllib.parse import urlencode

import httpx

from artifacts import ArtifactError
from citations import source_url
from information_components import _number, _text, render, source
from local_tools import _function

RATES_ENDPOINT = "https://api.frankfurter.dev/v2/rate/"
IMAGES_ENDPOINT = "https://api.openverse.org/v1/images/"
FINNHUB_ENDPOINT = "https://finnhub.io/api/v1/"
FOOTBALL_ENDPOINT = "https://api.football-data.org/v4/competitions/"
BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/"
ROUTE_ENDPOINT = "https://api.heigit.org/openrouteservice/v2/directions/"
MAX_BYTES = 512 * 1024
_REQUEST_GUARD = ContextVar("information_request_guard", default=None)

PROVIDERS = {
    "finnhub": {"label": "Finnhub US markets", "docs": "https://finnhub.io/docs/api/quote", "scope": "US-listed stock quote and company profile reads. Two requests per quote; coverage and delay depend on your plan.", "header": "X-Finnhub-Token"},
    "football": {"label": "football-data.org", "docs": "https://docs.football-data.org/general/v4/competition.html", "scope": "Football competition schedules, scores and standings. Coverage, delay and allowance depend on your plan.", "header": "X-Auth-Token"},
    "brave": {"label": "Brave Search", "docs": "https://api-dashboard.search.brave.com/documentation/services/place-search", "scope": "Place search and product web discovery. Each approved lookup uses your separately provisioned Search API allowance.", "header": "X-Subscription-Token"},
    "openrouteservice": {"label": "HeiGIT openrouteservice", "docs": "https://playground.heigit.org/", "scope": "Calculate a driving, walking or cycling route through two to five explicit coordinate stops. Requested stops are sent to HeiGIT. No live traffic, device location, navigation or automatic refresh.", "header": "Authorization"},
}

_STRING = {"type": "string"}
_NUMBER = {"type": "number"}
_UNITS = {"type": "string", "enum": ["metric", "imperial"]}
TOOLS = [
    _function("hourly_weather", "Get the next one to 48 UTC hours of Open-Meteo model weather at explicit coordinates. Public personal/noncommercial service; no alerts or device location.", {"latitude": _NUMBER, "longitude": _NUMBER, "hours": {"type": "integer"}, "units": _UNITS}),
    _function("convert_currency", "Convert an explicit decimal amount using Frankfurter's latest available ECB reference rate. Daily reference, not an executable or intraday quote; no fees included. Currency codes are three letters.", {"amount": _STRING, "base": _STRING, "quote": _STRING}),
    _function("search_images", "Find up to six Openverse image references with provider-reported creators and licenses. Does not retrieve or visually inspect image pixels. license_type is all, commercial or modification.", {"query": _STRING, "license_type": {"type": "string", "enum": ["all", "commercial", "modification"]}}),
    _function("stock_quote", "Read a USD quote for a verified US-listed stock using a separately connected Finnhub key and native approval. Quote plus listing profile are fetched; international/ambiguous listings are unavailable. No automatic refresh.", {"symbol": _STRING}),
    _function("football_matches", "Read up to 20 football-data.org competition matches in an explicit ISO date interval of at most seven days. Requires connected provider and native approval. Competition is e.g. PL, CL, BL1 or PD.", {"competition": _STRING, "date_from": _STRING, "date_to": _STRING}),
    _function("football_standings", "Read a football-data.org competition's current overall standings, up to 32 teams. Requires a separately connected key and native approval; unavailable coverage is an error.", {"competition": _STRING}),
    _function("search_places", "Find up to six businesses or points of interest with Brave Place Search. Explicit location text and two-letter country required; no device location. Requires connected Brave key and native approval.", {"query": _STRING, "location": _STRING, "country": _STRING}),
    _function("search_products", "Discover up to six product-research web results using Brave Search. Returns search excerpts and sources, not verified retailer prices or stock. Requires connected Brave key and native approval. country is a two-letter code.", {"query": _STRING, "country": _STRING}),
    _function("route", "Calculate a route through two to five explicitly requested stops, in order, using connected HeiGIT openrouteservice and native approval. Stops require names and verified longitude/latitude; resolve ambiguous locations first. Driving, walking or cycling only; travel duration excludes live traffic. No navigation or device location.", {"profile": {"type": "string", "enum": ["driving-car", "foot-walking", "cycling-regular"]}, "stops": {"type": "array", "minItems": 2, "maxItems": 5, "items": {"type": "object", "properties": {"name": _STRING, "latitude": _NUMBER, "longitude": _NUMBER}, "required": ["name", "latitude", "longitude"], "additionalProperties": False}}}),
]
ARGUMENTS = {tool["name"]: set(tool["parameters"]["properties"]) for tool in TOOLS}
TOOL_PROVIDERS = {"stock_quote": "finnhub", "football_matches": "football", "football_standings": "football", "search_places": "brave", "search_products": "brave", "route": "openrouteservice"}


class ProviderError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_call(call):
    if not isinstance(call, dict) or call.get("namespace") not in {None, "live_info"}:
        raise ProviderError("Unknown information tool namespace.")
    name, raw = call.get("name"), call.get("arguments")
    if not isinstance(name, str) or not isinstance(raw, str) or len(raw) > 2000:
        raise ProviderError("Invalid information tool arguments.")
    name = name.removeprefix("live_info.")
    try:
        args = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, RecursionError):
        raise ProviderError("Invalid information tool arguments.") from None
    if name not in ARGUMENTS or not isinstance(args, dict) or set(args) != ARGUMENTS[name]:
        raise ProviderError("Unknown information tool or unsupported arguments.")
    return name, args


def token_value(value):
    if not isinstance(value, str) or not 8 <= len(value) <= 4096 or not value.isascii() or any(not 33 <= ord(c) <= 126 for c in value):
        raise ProviderError("Enter this provider's dedicated API token in the native secure field.")
    return value


def _endpoint_provider(endpoint):
    if re.fullmatch(re.escape(RATES_ENDPOINT) + r"[A-Z]{3}/[A-Z]{3}", endpoint) or endpoint == IMAGES_ENDPOINT:
        return None
    if endpoint in {FINNHUB_ENDPOINT + "quote", FINNHUB_ENDPOINT + "stock/profile2"}:
        return "finnhub"
    if re.fullmatch(re.escape(FOOTBALL_ENDPOINT) + r"[A-Z0-9]{2,10}/(?:matches|standings)", endpoint):
        return "football"
    if endpoint in {BRAVE_ENDPOINT + "local/place_search", BRAVE_ENDPOINT + "web/search"}:
        return "brave"
    if endpoint in {ROUTE_ENDPOINT + profile + "/geojson" for profile in ("driving-car", "foot-walking", "cycling-regular")}:
        return "openrouteservice"
    raise ProviderError("Unsupported information provider endpoint.")


async def fetch(endpoint, params, *, credential=None, transport=None, decimal_numbers=False, json_body=None):
    guard = _REQUEST_GUARD.get()
    if guard:
        guard()
    provider = _endpoint_provider(endpoint)
    if (provider == "openrouteservice") != (json_body is not None) or json_body is not None and params:
        raise ProviderError("Only the fixed route service accepts an explicit JSON request body.")
    headers = {"Accept": "application/json", "User-Agent": "APRIL/2.8 (personal information lookup)"}
    if provider:
        if credential is None:
            raise ProviderError("Connect " + PROVIDERS[provider]["label"] + " in Connections before using this lookup.")
        headers[PROVIDERS[provider]["header"]] = token_value(credential)
        if provider == "brave":
            headers["api-version"] = "2026-03-04" if endpoint.endswith("local/place_search") else "2023-10-11"
    elif credential is not None:
        raise ProviderError("Public information requests cannot receive account credentials.")
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0), follow_redirects=False,
                                 trust_env=False, transport=transport, headers=headers) as client:
        async with client.stream("POST" if json_body is not None else "GET", endpoint, params=params, **({"json": json_body} if json_body is not None else {})) as response:
            if response.status_code == 429:
                raise ProviderError("This information provider's request allowance was reached. No retry was made; try again later.")
            if response.status_code in {401, 403}:
                raise ProviderError("The provider rejected authorization or this endpoint is unavailable on the connected plan.")
            if response.status_code != 200:
                raise ProviderError("The information provider did not return a successful response. The requested coverage may be unavailable.")
            accepted = {"application/json", "application/geo+json"} if provider == "openrouteservice" else {"application/json"}
            if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in accepted:
                raise ProviderError("The information provider returned an unsupported response type.")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise ProviderError("The information response exceeded the bounded download limit.")
    try:
        data = json.loads(body, parse_float=Decimal if decimal_numbers else float, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise ProviderError("The information provider returned invalid JSON.") from None
    if not isinstance(data, dict) or data.get("error"):
        raise ProviderError("The information provider could not supply the requested data.")
    if guard:
        guard()
    return data


def receipt(title, endpoint, params, note):
    return source({"title": title, "url": endpoint + ("?" + urlencode(params) if params else ""), "checked_at": now(), "note": note})


def _query(value, maximum=200):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ProviderError("Use ordinary search text without control characters.")
    value = _text(value, maximum).strip()
    if len(value) < 2:
        raise ProviderError("Use at least two characters in the search query.")
    return value


def _country(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{2}", value):
        raise ProviderError("Use an explicit two-letter country code.")
    return value.upper()


def _component(kind, data, **extra):
    render(kind, data)
    return {"component": {"kind": kind, "data": data}, **extra}


def _rows(data, key, maximum=100):
    rows = data.get(key)
    if not isinstance(rows, list) or len(rows) > maximum or any(not isinstance(row, dict) for row in rows):
        raise ProviderError("The information provider returned an unexpected result list.")
    return rows


async def hourly_weather(latitude, longitude, hours, units, *, transport=None, **_):
    from live_information import WEATHER_ENDPOINT, _fetch, _time
    latitude, longitude = _number(latitude, -90, 90), _number(longitude, -180, 180)
    if type(hours) is not int or not 1 <= hours <= 48 or units not in {"metric", "imperial"}:
        raise ProviderError("Choose one to 48 forecast hours and metric or imperial units.")
    temp, wind, rain = ("°C", "km/h", "mm") if units == "metric" else ("°F", "mph", "inch")
    expected = {"time": "iso8601", "temperature_2m": temp, "relative_humidity_2m": "%", "precipitation_probability": "%", "precipitation": rain, "weather_code": "wmo code", "wind_speed_10m": wind}
    params = {"latitude": latitude, "longitude": longitude, "timezone": "GMT", "forecast_hours": hours,
              "hourly": ",".join(key for key in expected if key != "time"), "temperature_unit": "celsius" if units == "metric" else "fahrenheit",
              "wind_speed_unit": "kmh" if units == "metric" else "mph", "precipitation_unit": rain}
    data = await _fetch(WEATHER_ENDPOINT, params, transport=transport)
    if data.get("utc_offset_seconds") != 0 or data.get("timezone") not in {"GMT", "UTC", "Etc/GMT", "Etc/UTC"}:
        raise ProviderError("The weather provider did not preserve the requested UTC timezone.")
    values, unit_tags = data.get("hourly"), data.get("hourly_units")
    if not isinstance(values, dict) or not isinstance(unit_tags, dict) or any(unit_tags.get(k) != v for k, v in expected.items()):
        raise ProviderError("The weather provider returned missing or unexpected hourly units.")
    if any(not isinstance(values.get(k), list) or len(values[k]) != hours for k in expected):
        raise ProviderError("The weather provider returned an incomplete hourly forecast; missing hours were not filled in.")
    grid_lat, grid_lon = _number(data.get("latitude"), -90, 90), _number(data.get("longitude"), -180, 180)
    evidence = receipt("Open-Meteo hourly forecast · CC BY 4.0", WEATHER_ENDPOINT, params,
                       f"Numerical weather-model forecast. Model grid {grid_lat:g}, {grid_lon:g}; requested coordinates {latitude:g}, {longitude:g}. UTC hours; no automatic refresh or severe-weather alerts.")
    card = {"title": "Hourly weather forecast", "location": f"{latitude:.4f}, {longitude:.4f}", "source": evidence,
            "units": {"temperature": temp, "wind": wind, "precipitation": rain}, "hours": [
                {"time": _time(values["time"][i]), "temperature": values["temperature_2m"][i], "humidity": values["relative_humidity_2m"][i],
                 "precipitation_probability": values["precipitation_probability"][i], "precipitation": values["precipitation"][i],
                 "code": values["weather_code"][i], "wind_speed": values["wind_speed_10m"][i]} for i in range(hours)]}
    return _component("april-hourly", card, source=evidence, coverage=f"{hours} consecutive forecast hours, UTC. Model estimates, not station observations.")


async def convert_currency(amount, base, quote, *, transport=None, **_):
    if not isinstance(amount, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?", amount):
        raise ProviderError("Use a nonnegative decimal amount with at most 12 whole digits and eight decimal places.")
    if any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z]{3}", v) for v in (base, quote)):
        raise ProviderError("Use three-letter currency codes.")
    base, quote = base.upper(), quote.upper()
    if base == quote:
        raise ProviderError("Choose two different currencies; same-currency amounts need no rate lookup.")
    endpoint, params = RATES_ENDPOINT + base + "/" + quote, {"providers": "ecb"}
    data = await fetch(endpoint, params, transport=transport, decimal_numbers=True)
    if data.get("base") != base or data.get("quote") != quote:
        raise ProviderError("The rate provider returned a different currency pair.")
    value = data.get("rate")
    if type(value) not in {int, Decimal} or not Decimal(value).is_finite() or not Decimal("1e-12") <= Decimal(value) <= Decimal("1e12"):
        raise ProviderError("The provider did not return a bounded positive reference rate.")
    rate = Decimal(value)
    if len(rate.as_tuple().digits) > 30:
        raise ProviderError("The provider reference rate exceeded the supported decimal precision.")
    effective = data.get("date")
    if not isinstance(effective, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", effective) or date.fromisoformat(effective) > datetime.now(timezone.utc).date():
        raise ProviderError("The rate provider returned an invalid reference date.")
    with localcontext() as context:
        context.prec = 50
        converted = format(Decimal(amount) * rate, "f")
    evidence = receipt("Frankfurter · ECB reference rate", endpoint, params,
                       "ECB daily reference via Frankfurter. Weekends and holidays may use the latest working-day rate. Not an intraday, bank or executable quote; fees and spreads excluded.")
    card = {"title": "Currency reference conversion", "amount": amount, "base": base, "quote": quote,
            "rate": format(rate, "f"), "converted": converted, "date": effective, "source": evidence}
    return _component("april-rates", card, source=evidence, coverage="Latest available ECB daily reference for this pair; not a live trading quote.")


async def search_images(query, license_type, *, transport=None, **_):
    query = _query(query)
    if license_type not in {"all", "commercial", "modification"}:
        raise ProviderError("Choose all, commercial or modification for the license filter.")
    params = {"q": query, "page_size": 6, "page": 1, "mature": "false", "filter_dead": "true"}
    if license_type != "all":
        params["license_type"] = license_type
    data = await fetch(IMAGES_ENDPOINT, params, transport=transport)
    evidence = receipt("Openverse image search", IMAGES_ENDPOINT, params,
                       "Provider metadata only; image pixels were not fetched or visually inspected. Check the original source and license before reuse.")
    images, skipped = [], 0
    for row in _rows(data, "results", 6):
        try:
            title = _text(row.get("title") or "Untitled image", 220)
            image_url, landing = source_url(row.get("url")), source_url(row.get("foreign_landing_url"))
            if not image_url or not landing:
                raise ArtifactError("Image has no safe source link.")
            item = {"title": title, "alt": "Provider title: " + title + ". Image pixels have not been inspected.", "image_url": image_url,
                    "source": {"title": title, "url": landing, "checked_at": evidence["checked_at"], "note": "Discovered through Openverse. License and creator are provider-reported metadata; the original page was not fetched."}}
            if row.get("creator"):
                item["creator"] = _text(row["creator"], 220)
            if row.get("license"):
                item["license"] = _text(str(row["license"]).upper() + (" " + str(row["license_version"]) if row.get("license_version") else ""), 100)
            render("april-images", {"title": "Check", "images": [item]})
            images.append(item)
        except (ArtifactError, ValueError, TypeError):
            skipped += 1
    result = {"source": evidence, "coverage": "Up to six provider-indexed references. No visual inspection, automatic image loading or guaranteed reuse rights.", "skipped": skipped, "results": len(images)}
    if images:
        result.update(_component("april-images", {"title": "Image references for " + query[:150], "images": images}))
    return result


async def stock_quote(symbol, *, credential=None, transport=None, **_):
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,14}", symbol):
        raise ProviderError("Use a US-listed stock ticker such as AAPL or MSFT.")
    symbol = symbol.upper()
    params = {"symbol": symbol}
    quote = await fetch(FINNHUB_ENDPOINT + "quote", params, credential=credential, transport=transport)
    profile = await fetch(FINNHUB_ENDPOINT + "stock/profile2", params, credential=credential, transport=transport)
    # profile2.currency is the company's *filing* currency, not necessarily the
    # price currency (e.g. a foreign issuer's US-listed ADR). Do not reuse it.
    # This adapter accepts only explicit US exchange listings, quoted in USD.
    us_exchanges = {"NASDAQ", "NASDAQ NMS - GLOBAL MARKET", "NASDAQ/NGS (GLOBAL SELECT MARKET)",
                    "NASDAQ/NGM (GLOBAL MARKET)", "NASDAQ/CAPITAL MARKET", "NASDAQ/NMS (GLOBAL MARKET)",
                    "NYSE", "NEW YORK STOCK EXCHANGE, INC.", "NYSE ARCA", "NYSE MKT LLC", "NYSE AMERICAN"}
    if profile.get("ticker") != symbol or profile.get("exchange") not in us_exchanges:
        raise ProviderError("This adapter requires a verified supported US exchange listing. International or ambiguous quote currency was not inferred.")
    if type(quote.get("t")) is not int or quote["t"] <= 0 or _number(quote.get("c"), 0, 1e15) == 0:
        raise ProviderError("The provider did not supply a price with a valid market timestamp.")
    evidence = receipt("Finnhub stock quote", FINNHUB_ENDPOINT + "quote", params,
                       "USD quote for a US exchange listing verified with Finnhub stock/profile2. Company filing currency is not used as quote currency. Coverage and delay depend on the connected plan. No automatic refresh.")
    row = {"symbol": symbol, "name": _text(profile.get("name"), 180), "price": quote["c"], "currency": "USD",
           "as_of": datetime.fromtimestamp(quote["t"], timezone.utc).replace(microsecond=0).isoformat(), "source": evidence}
    for key, field in (("d", "change"), ("dp", "change_percent")):
        if quote.get(key) is not None:
            row[field] = _number(quote[key])
    if profile.get("exchange"):
        row["exchange"] = _text(profile["exchange"], 160)
    return _component("april-market", {"title": "Stock quote · " + symbol, "quotes": [row]}, source=evidence,
                      profile_source=receipt("Finnhub company profile", FINNHUB_ENDPOINT + "stock/profile2", params, "Provider-supplied ticker, company name and US listing exchange; filing currency is not price currency."),
                      coverage="Supported US listings only, USD, with the provider quote timestamp. Not a streaming feed; plan restrictions and market closure may mean an older price.")


def _competition(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]{2,10}", value):
        raise ProviderError("Use a football-data competition code, such as PL, CL, BL1 or PD.")
    return value.upper()


async def football_matches(competition, date_from, date_to, *, credential=None, transport=None, **_):
    competition = _competition(competition)
    if any(not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", v) for v in (date_from, date_to)):
        raise ProviderError("Use ISO dates for the match interval.")
    if not 0 <= (date.fromisoformat(date_to) - date.fromisoformat(date_from)).days <= 6:
        raise ProviderError("Choose an ordered match interval of at most seven calendar days.")
    endpoint, params = FOOTBALL_ENDPOINT + competition + "/matches", {"dateFrom": date_from, "dateTo": date_to}
    data = await fetch(endpoint, params, credential=credential, transport=transport)
    evidence = receipt("football-data.org match snapshot", endpoint, params, "Reported status and scores at source check. Coverage and delay depend on the connected plan; no automatic polling.")
    statuses = {"SCHEDULED": "scheduled", "TIMED": "scheduled", "IN_PLAY": "live", "PAUSED": "live", "FINISHED": "final", "POSTPONED": "postponed", "CANCELLED": "cancelled"}
    events, skipped = [], 0
    rows = _rows(data, "matches", 200)
    for row in rows[:20]:
        try:
            event = {"competition": _text(row.get("competition", {}).get("name") or data.get("competition", {}).get("name"), 180),
                     "home": _text(row.get("homeTeam", {}).get("name"), 180), "away": _text(row.get("awayTeam", {}).get("name"), 180),
                     "start": row.get("utcDate"), "status": statuses[row.get("status")], "source": evidence}
            from information_components import timestamp
            if not date.fromisoformat(date_from) <= timestamp(event["start"], future=True).date() <= date.fromisoformat(date_to):
                raise ArtifactError("The provider returned a match outside the requested date interval.")
            if event["status"] in {"live", "final"}:
                score = row.get("score", {}).get("fullTime", {})
                event.update(home_score=score.get("home"), away_score=score.get("away"))
            if row.get("venue"):
                event["venue"] = _text(row["venue"], 220)
            render("april-sports", {"title": "Check", "events": [event]})
            events.append(event)
        except (ArtifactError, ValueError, TypeError, KeyError, AttributeError):
            skipped += 1
    result = {"source": evidence, "coverage": "Football only; up to 20 returned matches. Unsupported statuses or incomplete scores are omitted, never inferred.", "skipped": skipped, "omitted": max(0, len(rows) - 20), "results": len(events)}
    if events:
        result.update(_component("april-sports", {"title": competition + " match snapshots", "events": events}))
    return result


async def football_standings(competition, *, credential=None, transport=None, **_):
    competition = _competition(competition)
    endpoint = FOOTBALL_ENDPOINT + competition + "/standings"
    data = await fetch(endpoint, {}, credential=credential, transport=transport)
    tables = [v for v in _rows(data, "standings", 32) if v.get("type") == "TOTAL"]
    if len(tables) != 1:
        raise ProviderError("This competition does not expose one overall standings table. Grouped or unavailable tables were not combined.")
    rows = _rows(tables[0], "table", 32)
    if not rows:
        raise ProviderError("The provider has no standings for this competition.")
    evidence = receipt("football-data.org standings", endpoint, {}, "Provider overall standings at source check. Coverage and delay depend on the connected plan. No automatic refresh.")
    standings = [{"position": r.get("position"), "team": _text((r.get("team") or {}).get("name"), 180),
                  "played": r.get("playedGames"), "won": r.get("won"), "drawn": r.get("draw"), "lost": r.get("lost"),
                  "points": r.get("points"), "goals_for": r.get("goalsFor"), "goals_against": r.get("goalsAgainst"), "goal_difference": r.get("goalDifference")} for r in rows]
    return _component("april-standings", {"title": _text(data.get("competition", {}).get("name") or competition, 180) + " standings", "rows": standings, "source": evidence}, source=evidence,
                      coverage="Current overall table supplied by the provider. Deductions and tie breakers follow the provider's ordering.")


def _excerpt(value, maximum=650):
    # Search markup is flattened to ordinary text before the strict renderer.
    if not isinstance(value, str):
        return "No description supplied by the search provider."
    return _text(unescape(re.sub(r"<[^>]{0,1000}>", "", value))[:maximum], maximum, empty=True) or "No description supplied by the search provider."


async def search_places(query, location, country, *, credential=None, transport=None, **_):
    query, location, country = _query(query), _query(location, 160), _country(country)
    endpoint = BRAVE_ENDPOINT + "local/place_search"
    params = {"q": query, "location": location, "country": country, "count": 6, "search_lang": "en", "safesearch": "strict", "units": "metric"}
    data = await fetch(endpoint, params, credential=credential, transport=transport)
    evidence = receipt("Brave Place Search", endpoint, params, "Indexed business/place metadata. No device location or map tiles were loaded. Verify hours and availability directly.")
    places, skipped = [], 0
    for row in _rows(data, "results", 6):
        try:
            name = _text(row.get("title"), 220)
            link = source_url(row.get("provider_url")) or source_url(row.get("url"))
            if not link:
                raise ArtifactError("No safe place source.")
            item = {"name": name, "source": {"title": name, "url": link, "checked_at": evidence["checked_at"], "note": "Place metadata from Brave Search; the linked page was not fetched."}}
            address = row.get("postal_address") or {}
            if address.get("displayAddress"):
                item["address"] = _text(address["displayAddress"], 500)
            coordinates = row.get("coordinates")
            if isinstance(coordinates, list) and len(coordinates) == 2:
                item["latitude"], item["longitude"] = _number(coordinates[0], -90, 90), _number(coordinates[1], -180, 180)
            categories = row.get("categories")
            if isinstance(categories, list) and categories:
                item["category"] = _text(", ".join(v for v in categories[:3] if isinstance(v, str))[:100], 100)
            if row.get("description"):
                item["detail"] = _excerpt(row["description"], 1200)
            render("april-places", {"title": "Check", "places": [item]})
            places.append(item)
        except (ArtifactError, ValueError, TypeError, AttributeError):
            skipped += 1
    result = {"source": evidence, "coverage": "Up to six indexed businesses/points of interest. No guarantee of open status, stock or complete local coverage.", "skipped": skipped, "results": len(places)}
    if places:
        result.update(_component("april-places", {"title": query[:100] + " · " + location[:60], "places": places}))
    return result


async def search_products(query, country, *, credential=None, transport=None, **_):
    query, country = _query(query), _country(country)
    endpoint = BRAVE_ENDPOINT + "web/search"
    params = {"q": query, "country": country, "count": 6, "search_lang": "en", "safesearch": "strict", "text_decorations": "false", "result_filter": "web"}
    data = await fetch(endpoint, params, credential=credential, transport=transport)
    evidence = receipt("Brave product research search", endpoint, params, "Web discovery results, not a structured retailer inventory or price feed. Search snippets are not verified product specifications.")
    web = data.get("web", {})
    if not isinstance(web, dict):
        raise ProviderError("The search provider returned an invalid web result set.")
    rows = _rows(web, "results", 6) if "results" in web else []
    products, skipped = [], 0
    for row in rows:
        try:
            link = source_url(row.get("url"))
            if not link:
                raise ArtifactError("No safe product source.")
            name = _text(row.get("title"), 220)
            item = {"name": name, "values": [_excerpt(row.get("description")), "Price and availability were not verified."],
                    "source": {"title": name, "url": link, "checked_at": evidence["checked_at"], "note": "Search result indexed by Brave. The destination was not fetched; verify product details and seller terms."}}
            render("april-products", {"title": "Check", "criteria": ["Search excerpt", "Verification"], "products": [item]})
            products.append(item)
        except (ArtifactError, ValueError, TypeError):
            skipped += 1
    result = {"source": evidence, "coverage": "Up to six web discovery candidates, including possible reviews or category pages. No inventory, live price or seller-vetting claim.", "skipped": skipped, "results": len(products)}
    if products:
        result.update(_component("april-products", {"title": "Product research · " + query[:150], "description": "Discovery candidates; open the sources to verify the exact product, price and availability.", "criteria": ["Search excerpt", "Verification"], "products": products}))
    return result


async def route(profile, stops, *, credential=None, transport=None):
    from route_information import PROFILES, coordinates, stops as validate_stops
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ProviderError("Choose driving-car, foot-walking or cycling-regular for the route.")
    selected = validate_stops(stops)
    endpoint = ROUTE_ENDPOINT + profile + "/geojson"
    body = {"coordinates": [[row["longitude"], row["latitude"]] for row in selected],
            "instructions": True, "language": "en", "units": "m", "geometry_simplify": False}
    data = await fetch(endpoint, {}, credential=credential, transport=transport, json_body=body)
    features = data.get("features")
    if data.get("type") != "FeatureCollection" or not isinstance(features, list) or len(features) != 1 or not isinstance(features[0], dict):
        raise ProviderError("The route provider did not return exactly one GeoJSON route.")
    feature = features[0]
    geometry, props = feature.get("geometry"), feature.get("properties")
    if feature.get("type") != "Feature" or not isinstance(geometry, dict) or geometry.get("type") != "LineString" or not isinstance(props, dict):
        raise ProviderError("The route provider returned unsupported route geometry.")
    points = coordinates(geometry.get("coordinates"))
    summary, waypoints, segments = props.get("summary"), props.get("way_points"), props.get("segments")
    if (not isinstance(summary, dict) or not isinstance(waypoints, list) or len(waypoints) != len(selected)
            or any(type(i) is not int or not 0 <= i < len(points) for i in waypoints)
            or waypoints != sorted(waypoints) or waypoints[0] != 0 or waypoints[-1] != len(points) - 1
            or not isinstance(segments, list) or len(segments) != len(selected) - 1):
        raise ProviderError("The route summary or stop sequence is incomplete.")
    distance, duration = _number(summary.get("distance"), 0, 1e8), _number(summary.get("duration"), 0, 1e8)
    steps = []
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get("steps"), list) or not segment["steps"] or len(segment["steps"]) > 500:
            raise ProviderError("The route instructions are missing or exceed the bounded preview.")
        for step in segment["steps"]:
            if not isinstance(step, dict):
                raise ProviderError("The route provider returned invalid instructions.")
            steps.append({"instruction": _text(step.get("instruction"), 600),
                          "distance_m": _number(step.get("distance"), 0, 1e8), "duration_s": _number(step.get("duration"), 0, 1e8)})
    # Keep endpoints and every snapped stop when reducing route geometry for a
    # bounded transcript. The route totals and instructions remain exact.
    keep = sorted(set(waypoints) | {round(i * (len(points) - 1) / min(399, len(points) - 1)) for i in range(min(400, len(points)))})
    mapped = {old: new for new, old in enumerate(keep)}
    checked = receipt("HeiGIT openrouteservice directions", endpoint, {},
        "Calculated route for the displayed stops. © openrouteservice.org by HeiGIT | Map data © OpenStreetMap contributors. No live traffic or current access verification.")
    return _component("april-route", {"title": PROFILES[profile] + " route", "profile": profile, "stops": selected,
        "geometry": [points[i] for i in keep], "waypoints": [mapped[i] for i in waypoints],
        "distance_m": distance, "duration_s": duration, "steps": steps[:120], "omitted_steps": max(0, len(steps) - 120),
        "geometry_simplified": len(keep) < len(points), "source": checked}, source=checked,
        coverage="One provider-calculated route, bounded schematic geometry and instructions. No live traffic, transit, map tiles, location tracking or navigation.")


HANDLERS = {name: globals()[name] for name in ARGUMENTS}


async def execute(name, args, *, credential=None, transport=None, request_guard=None):
    if name not in HANDLERS or set(args) != ARGUMENTS[name]:
        raise ProviderError("Unknown information tool or unsupported arguments.")
    if name in TOOL_PROVIDERS and credential is None:
        raise ProviderError("Connect " + PROVIDERS[TOOL_PROVIDERS[name]]["label"] + " in Connections before using this lookup.")
    if name not in TOOL_PROVIDERS and credential is not None:
        raise ProviderError("Public information requests cannot receive account credentials.")
    context = _REQUEST_GUARD.set(request_guard)
    try:
        return await HANDLERS[name](**args, credential=credential, transport=transport)
    finally:
        _REQUEST_GUARD.reset(context)
