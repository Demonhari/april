"""Offline provider contracts: exact facts, scopes, receipts and fail-closed errors."""
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone

import httpx

from information_providers import ProviderError, fetch
from live_information import append_component_receipts, component_receipt, execute_live_tool
from rich import render_block
from tool_parallel import read_only_call


def call(name, **args):
    return {"namespace": "live_info", "name": name, "arguments": json.dumps(args)}


def now():
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def hourly(hours=3):
    return {"latitude": 12.9, "longitude": 77.6, "timezone": "GMT", "utc_offset_seconds": 0,
            "hourly_units": {"time": "iso8601", "temperature_2m": "°C", "relative_humidity_2m": "%", "precipitation_probability": "%", "precipitation": "mm", "weather_code": "wmo code", "wind_speed_10m": "km/h"},
            "hourly": {"time": [(now().replace(minute=0) + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)],
                       "temperature_2m": list(range(20, 20 + hours)), "relative_humidity_2m": [50]*hours, "precipitation_probability": [10]*hours,
                       "precipitation": [0.1]*hours, "weather_code": [1]*hours, "wind_speed_10m": [8.1]*hours}}


def market(path):
    return {"ticker": "AAPL", "name": "Apple", "currency": "EUR", "exchange": "NASDAQ"} if path.endswith("profile2") else {"c": 210.15, "d": -1.2, "dp": -.56, "t": int((now()-timedelta(hours=4)).timestamp())}


class InformationProviderTests(unittest.IsolatedAsyncioTestCase):
    async def run_lookup(self, name, payload, args, *, credential=None):
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=payload)
        result = await execute_live_tool(call(name, **args), enabled=True, credential=credential, transport=httpx.MockTransport(handler))
        return result, requests

    async def test_hourly_exact_units_times_and_no_missing_values(self):
        args = dict(latitude=12.97, longitude=77.59, hours=3, units="metric")
        result, requests = await self.run_lookup("hourly_weather", hourly(), args)
        self.assertNotIn("error", result)
        self.assertEqual(requests[0].url.params["forecast_hours"], "3")
        self.assertEqual(requests[0].url.params["timezone"], "GMT")
        self.assertEqual(result["source"]["url"], str(requests[0].url))
        card = result["component"]["data"]
        self.assertEqual(card["hours"][2]["temperature"], 22)
        self.assertTrue(card["hours"][0]["time"].endswith("+00:00"))
        html = render_block("april-hourly", json.dumps(card))
        self.assertIn("Temperature trend", html)
        self.assertIn("UTC", html)
        self.assertNotIn("<script", html)
        receipt = component_receipt(result)
        self.assertEqual(append_component_receipts("Answer", [receipt, receipt]).count("```april-hourly"), 1)
        cases = []
        body = hourly(); body["hourly"]["precipitation"][1] = None; cases.append(body)
        body = hourly(); body["hourly"]["time"][1] = body["hourly"]["time"][0]; cases.append(body)
        body = hourly(); body["hourly_units"]["temperature_2m"] = "°F"; cases.append(body)
        body = hourly(); body["utc_offset_seconds"] = 19800; cases.append(body)
        for body in cases:
            result, _ = await self.run_lookup("hourly_weather", body, args)
            self.assertIn("error", result)
            self.assertNotIn("component", result)

    async def test_currency_uses_ecb_date_and_exact_decimal_arithmetic(self):
        requests = []
        def handler(request):
            requests.append(request)
            self.assertEqual(request.url.path, "/v2/rate/USD/INR")
            self.assertEqual(request.url.params["providers"], "ecb")
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, text='{"date":"' + now().date().isoformat() + '","base":"USD","quote":"INR","rate":83.1234567890123456789}', headers={"content-type": "application/json"})
        result = await execute_live_tool(call("convert_currency", amount="0.10", base="usd", quote="inr"), enabled=True, transport=httpx.MockTransport(handler))
        self.assertNotIn("error", result)
        card = result["component"]["data"]
        self.assertEqual(card["rate"], "83.1234567890123456789")
        self.assertEqual(card["converted"], "8.312345678901234567890")
        self.assertIn("ECB daily reference", result["source"]["note"])
        self.assertEqual(result["source"]["url"], str(requests[0].url))
        card["converted"] = "8.31"
        self.assertIsNone(render_block("april-rates", json.dumps(card)))

    async def test_image_search_returns_licenses_without_fetching_pixels_or_sources(self):
        payload = {"results": [{"title": "Coast <script>x</script>", "url": "https://images.example/a.jpg", "foreign_landing_url": "https://photos.example/a", "creator": "Example creator", "license": "by", "license_version": "4.0"},
                               {"title": "Unsafe", "url": "http://127.0.0.1/private", "foreign_landing_url": "https://photos.example/b"}]}
        result, requests = await self.run_lookup("search_images", payload, {"query": "coast", "license_type": "commercial"})
        self.assertNotIn("error", result)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.host, "api.openverse.org")
        self.assertEqual(requests[0].url.params["license_type"], "commercial")
        self.assertEqual(result["skipped"], 1)
        image = result["component"]["data"]["images"][0]
        self.assertEqual(image["license"], "BY 4.0")
        self.assertIn("not been inspected", image["alt"])
        html = render_block("april-images", json.dumps(result["component"]["data"]))
        self.assertNotIn("<img", html)
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;", html)

    async def test_stock_quote_verifies_listing_and_does_not_use_filing_currency(self):
        requests = []
        def handler(request):
            requests.append(request)
            self.assertEqual(request.url.host, "finnhub.io")
            self.assertEqual(request.headers["x-finnhub-token"], "dedicated-finnhub-key")
            self.assertNotIn("token", request.url.params)
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, json=market(request.url.path))
        result = await execute_live_tool(call("stock_quote", symbol="AAPL"), enabled=True, credential="dedicated-finnhub-key", transport=httpx.MockTransport(handler))
        self.assertNotIn("error", result)
        self.assertEqual(len(requests), 2)
        quote = result["component"]["data"]["quotes"][0]
        self.assertEqual(quote["currency"], "USD")
        self.assertEqual(quote["change"], -1.2)
        self.assertEqual(quote["as_of"], datetime.fromtimestamp(market("quote")["t"], timezone.utc).isoformat())
        self.assertNotIn("dedicated-finnhub-key", json.dumps(result))
        self.assertIn("filing currency is not price currency", result["profile_source"]["note"])
        def overseas(request):
            payload = market(request.url.path)
            if "exchange" in payload:
                payload["exchange"] = "London Stock Exchange"
            return httpx.Response(200, json=payload)
        result = await execute_live_tool(call("stock_quote", symbol="AAPL"), enabled=True, credential="dedicated-finnhub-key", transport=httpx.MockTransport(overseas))
        self.assertIn("error", result)
        self.assertNotIn("component", result)

    async def test_football_retains_actual_statuses_and_omits_missing_scores(self):
        base = {"competition": {"name": "Premier League"}, "homeTeam": {"name": "Home"}, "awayTeam": {"name": "Away"}, "utcDate": now().isoformat(), "status": "IN_PLAY", "score": {"fullTime": {"home": 2, "away": 1}}}
        missing = copy.deepcopy(base); missing["score"]["fullTime"]["away"] = None
        postponed = copy.deepcopy(base); postponed["status"] = "POSTPONED"
        payload = {"matches": [base, missing, postponed]}
        result, requests = await self.run_lookup("football_matches", payload, {"competition": "pl", "date_from": now().date().isoformat(), "date_to": now().date().isoformat()}, credential="football-key")
        self.assertNotIn("error", result)
        self.assertEqual(requests[0].url.path, "/v4/competitions/PL/matches")
        self.assertEqual(requests[0].headers["x-auth-token"], "football-key")
        self.assertEqual(result["skipped"], 1)
        events = result["component"]["data"]["events"]
        self.assertEqual(events[0]["home_score"], 2)
        self.assertEqual(events[0]["status"], "live")
        self.assertEqual(events[1]["status"], "postponed")
        self.assertNotIn("home_score", events[1])

    async def test_standings_validate_totals_without_inventing_points(self):
        row = {"position": 1, "team": {"name": "Example FC"}, "playedGames": 5, "won": 3, "draw": 1, "lost": 1, "points": 8, "goalsFor": 9, "goalsAgainst": 3, "goalDifference": 6}
        payload = {"competition": {"name": "League"}, "standings": [{"type": "TOTAL", "table": [row]}]}
        result, _ = await self.run_lookup("football_standings", payload, {"competition": "PL"}, credential="football-key")
        self.assertNotIn("error", result)
        self.assertEqual(result["component"]["data"]["rows"][0]["points"], 8)  # deductions are not overwritten
        row["playedGames"] = 6
        result, _ = await self.run_lookup("football_standings", payload, {"competition": "PL"}, credential="football-key")
        self.assertIn("error", result)

    async def test_brave_discovery_is_versioned_and_does_not_invent_price_or_open_status(self):
        place = {"title": "Cafe", "provider_url": "https://cafe.example/", "coordinates": [12.9, 77.6], "postal_address": {"displayAddress": "Example Street"}, "description": "<b>Provider description</b>", "categories": ["Cafe"]}
        result, requests = await self.run_lookup("search_places", {"results": [place]}, {"query": "coffee", "location": "Bengaluru India", "country": "in"}, credential="brave-key")
        self.assertNotIn("error", result)
        self.assertEqual(requests[0].headers["api-version"], "2026-03-04")
        self.assertEqual(requests[0].headers["x-subscription-token"], "brave-key")
        self.assertEqual(result["component"]["data"]["places"][0]["detail"], "Provider description")
        product = {"title": "Laptop candidates", "url": "https://retailer.example/laptops", "description": "<strong>From $50</strong> while supplies last"}
        result, requests = await self.run_lookup("search_products", {"web": {"results": [product]}}, {"query": "laptop", "country": "US"}, credential="brave-key")
        self.assertNotIn("error", result)
        self.assertEqual(requests[0].headers["api-version"], "2023-10-11")
        item = result["component"]["data"]["products"][0]
        self.assertNotIn("price", item)
        self.assertNotIn("availability", item)
        self.assertIn("not verified", item["values"][1])
        self.assertIn("destination was not fetched", item["source"]["note"])

    async def test_bad_arguments_and_absent_permission_or_connection_never_send_network(self):
        def forbidden(request):
            self.fail("Invalid or unauthorized arguments reached the network")
        transport = httpx.MockTransport(forbidden)
        calls = [call("convert_currency", amount="NaN", base="USD", quote="EUR"), call("convert_currency", amount="2", base="US/", quote="EUR"),
                 call("convert_currency", amount="1", base="USD", quote="USD"), call("hourly_weather", latitude=True, longitude=0, hours=2, units="metric"),
                 call("search_images", query="a", license_type="all"), call("stock_quote", symbol="AAPL"),
                 call("football_standings", competition="PL"), call("search_products", query="laptop", country="US"),
                 call("search_places", query="cafe", location="Paris", country="FR", url="https://elsewhere.example")]
        for request in calls:
            result = await execute_live_tool(request, enabled=True, transport=transport)
            self.assertIn("error", result)
        for enabled in (False, 1, "true", None):
            result = await execute_live_tool(call("search_images", query="landscape", license_type="all"), enabled=enabled, transport=transport)
            self.assertIn("error", result)
        with self.assertRaises(ProviderError):
            await fetch("https://other.example/path", {}, credential="provider-key", transport=transport)
        with self.assertRaises(ProviderError):
            await fetch("https://api.openverse.org/v1/images/", {}, credential="provider-key", transport=transport)

    async def test_provider_errors_do_not_follow_redirects_retry_or_echo_secrets(self):
        cases = [httpx.Response(302, headers={"location": "https://other.example"}), httpx.Response(401, text="secret-token"), httpx.Response(429),
                 httpx.Response(200, text="secret-token", headers={"content-type": "text/plain"}),
                 httpx.Response(200, text='{"rate":NaN}', headers={"content-type": "application/json"}),
                 httpx.Response(200, content=b" "*530000, headers={"content-type": "application/json"})]
        for response in cases:
            requests = []
            def handler(request):
                requests.append(request)
                return response
            result = await execute_live_tool(call("stock_quote", symbol="AAPL"), enabled=True, credential="secret-token", transport=httpx.MockTransport(handler))
            self.assertIn("error", result)
            self.assertNotIn("secret-token", json.dumps(result))
            self.assertEqual(len(requests), 1)

    def test_only_public_information_tools_are_parallel_read_safe(self):
        for name in ("hourly_weather", "convert_currency", "search_images"):
            self.assertTrue(read_only_call(call(name)))
        for name in ("stock_quote", "football_matches", "football_standings", "search_places", "search_products"):
            self.assertFalse(read_only_call(call(name)))

    def test_coordinate_plot_escapes_names_and_contains_no_remote_embeds(self):
        source = {"title": "Source", "url": "https://example.org", "checked_at": now().isoformat()}
        html = render_block("april-places", json.dumps({"title": "Places", "places": [
            {"name": "<script>alert(1)</script>", "latitude": 10, "longitude": 179, "source": source},
            {"name": "Across date line", "latitude": 11, "longitude": -179, "source": source}]}))
        self.assertIn("Coordinate overview; no street map", html)
        self.assertIn('data-coordinate-action="in"', html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<iframe", html)
        self.assertNotIn("<image", html)
        self.assertNotIn("<img", html)
