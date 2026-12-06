"""Fixed-origin weather is opt-in and fails closed on incomplete provider data."""
import json
import unittest
from datetime import datetime, timedelta, timezone

import httpx

from live_information import LIVE_TOOLS, append_component_receipts, component_receipt, execute_live_tool
from rich import render_block


def now():
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def forecast(days=2, imperial=False):
    temp, wind, rain = ("°F", "mph", "inch") if imperial else ("°C", "km/h", "mm")
    return {"latitude": 12.9, "longitude": 77.6, "timezone": "GMT", "utc_offset_seconds": 0,
        "current_units": {"time": "iso8601", "interval": "seconds", "temperature_2m": temp, "apparent_temperature": temp,
                          "relative_humidity_2m": "%", "precipitation": rain, "weather_code": "wmo code", "wind_speed_10m": wind},
        "current": {"time": now().strftime("%Y-%m-%dT%H:%M"), "temperature_2m": 24.3, "apparent_temperature": 25.1,
                    "relative_humidity_2m": 65, "precipitation": 0.1, "weather_code": 2, "wind_speed_10m": 8.4},
        "daily_units": {"time": "iso8601", "weather_code": "wmo code", "temperature_2m_max": temp, "temperature_2m_min": temp,
                        "precipitation_sum": rain, "precipitation_probability_max": "%"},
        "daily": {"time": [(now().date()+timedelta(days=i)).isoformat() for i in range(days)], "weather_code": [2]*days,
                  "temperature_2m_max": [28.2]*days, "temperature_2m_min": [19.4]*days, "precipitation_sum": [0.5]*days,
                  "precipitation_probability_max": [30]*days}}


def call(name="weather", **kwargs):
    return {"namespace": "live_info", "name": name, "arguments": json.dumps(kwargs or {"latitude": 12.97, "longitude": 77.59, "days": 2, "units": "metric"})}


class LiveInformationTests(unittest.IsolatedAsyncioTestCase):
    async def test_weather_uses_only_fixed_endpoint_and_exact_source_receipt(self):
        requests = []
        def handler(request):
            requests.append(request)
            self.assertEqual(str(request.url).split("?", 1)[0], "https://api.open-meteo.com/v1/forecast")
            self.assertEqual(request.url.params["timezone"], "GMT")
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("cookie", request.headers)
            return httpx.Response(200, json=forecast())
        result = await execute_live_tool(call(), enabled=True, transport=httpx.MockTransport(handler))
        self.assertNotIn("error", result)
        card = result["component"]["data"]
        self.assertEqual(card["current"]["temperature"], 24.3)
        self.assertEqual(card["days"][1]["precipitation_probability"], 30)
        self.assertEqual(card["source"]["url"], str(requests[0].url))
        self.assertEqual(card["source"], result["source"])
        receipt = component_receipt(result)
        self.assertTrue(receipt.startswith("\n\n```april-weather\n"))
        self.assertEqual(json.loads(receipt.split("\n")[3]), card)
        html = render_block("april-weather", json.dumps(card))
        self.assertIn("24.3", html)
        self.assertIn("not a station measurement", html)
        self.assertIn("Daily forecast · UTC dates", html)
        self.assertNotIn("<img", html)
        self.assertEqual(len(requests), 1)

    async def test_permission_and_argument_bounds_prevent_network(self):
        def fail(request):
            self.fail("No network request is authorized for invalid arguments or absent web consent")
        transport = httpx.MockTransport(fail)
        for enabled in (False, None, 1, "true"):
            result = await execute_live_tool(call(), enabled=enabled, transport=transport)
            self.assertIn("error", result)
        invalid = [call(latitude=True, longitude=1, days=2, units="metric"),
                   call(latitude=91, longitude=1, days=2, units="metric"),
                   call(latitude=1, longitude=float("nan"), days=2, units="metric"),
                   call(latitude=1, longitude=1, days=8, units="metric"),
                   call(latitude=1, longitude=1, days=True, units="metric"),
                   call(latitude=1, longitude=1, days=2, units="kelvin"),
                   call(latitude=1, longitude=1, days=2, units="metric", url="https://elsewhere.example/"),
                   call("search_locations", query="A", country_code=""),
                   call("search_locations", query="Bengaluru", country_code="IN&apikey=secret"),
                   {"name": "weather", "namespace": "other", "arguments": "{}"}]
        for request in invalid:
            with self.subTest(request=request):
                result = await execute_live_tool(request, enabled=True, transport=transport)
                self.assertIn("error", result)
                self.assertEqual(component_receipt(result), "")

    async def test_geocoding_preserves_ambiguity_and_encodes_query(self):
        requests = []
        def handler(request):
            requests.append(request)
            self.assertEqual(request.url.host, "geocoding-api.open-meteo.com")
            self.assertEqual(request.url.params["name"], "Springfield & region")
            self.assertEqual(request.url.params["countryCode"], "US")
            return httpx.Response(200, json={"results": [
                {"id": 1, "name": "Springfield", "country": "United States", "country_code": "US", "admin1": "Illinois", "latitude": 39.8, "longitude": -89.6},
                {"id": 2, "name": "Springfield", "country": "United States", "country_code": "US", "admin1": "Massachusetts", "latitude": 42.1, "longitude": -72.6}]})
        result = await execute_live_tool(call("search_locations", query="Springfield & region", country_code="us"), enabled=True, transport=httpx.MockTransport(handler))
        self.assertNotIn("error", result)
        self.assertEqual(len(result["locations"]), 2)
        self.assertIn("Illinois", component_receipt(result))
        self.assertIn("Massachusetts", component_receipt(result))
        self.assertIn("not a business directory", result["coverage"])
        self.assertEqual(len(requests), 1)
        result = await execute_live_tool(call("search_locations", query="No matches", country_code=""), enabled=True,
                                         transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))
        self.assertEqual(result["locations"], [])
        self.assertNotIn("component", result)

    async def test_imperial_units_are_requested_and_verified(self):
        def handler(request):
            self.assertEqual(request.url.params["temperature_unit"], "fahrenheit")
            self.assertEqual(request.url.params["wind_speed_unit"], "mph")
            self.assertEqual(request.url.params["precipitation_unit"], "inch")
            return httpx.Response(200, json=forecast(imperial=True))
        result = await execute_live_tool(call(latitude=12.97, longitude=77.59, days=2, units="imperial"), enabled=True, transport=httpx.MockTransport(handler))
        self.assertEqual(result["component"]["data"]["units"], {"temperature": "°F", "wind": "mph", "precipitation": "inch"})

    async def test_incomplete_or_mislabelled_weather_never_becomes_a_card(self):
        cases = []
        for section, key, value in (("current", "temperature_2m", None), ("current", "weather_code", 999),
                                     ("current", "temperature_2m", float("nan")), ("current", "relative_humidity_2m", 110),
                                     ("current_units", "temperature_2m", "°F"), ("daily", "precipitation_sum", [1]),
                                     ("daily", "time", [now().date().isoformat()]*2), ("daily", "temperature_2m_min", [45, 45])):
            item = forecast(); item[section][key] = value; cases.append(item)
        item = forecast(); item["utc_offset_seconds"] = 19800; cases.append(item)
        item = forecast(); item["current"]["time"] = (now()+timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"); cases.append(item)
        item = forecast(); item["daily"]["time"] = [(now().date()+timedelta(days=i+30)).isoformat() for i in range(2)]; cases.append(item)
        for body in cases:
            transport = httpx.MockTransport(lambda _, body=body: httpx.Response(200, content=json.dumps(body), headers={"content-type": "application/json"}))
            result = await execute_live_tool(call(), enabled=True, transport=transport)
            self.assertIn("error", result, body)
            self.assertNotIn("component", result)

    async def test_redirects_large_bodies_bad_json_and_timeouts_fail_without_followup(self):
        responses = [httpx.Response(302, headers={"location": "https://malicious.example/"}), httpx.Response(429),
                     httpx.Response(200, text="<script>bad</script>", headers={"content-type": "text/html"}),
                     httpx.Response(200, content=b'{bad', headers={"content-type": "application/json"}),
                     httpx.Response(200, content=b' '*270000, headers={"content-type": "application/json"})]
        for response in responses:
            requests = []
            def handler(request):
                requests.append(request)
                return response
            result = await execute_live_tool(call(), enabled=True, transport=httpx.MockTransport(handler))
            self.assertIn("error", result)
            self.assertEqual(len(requests), 1)
            self.assertNotIn("component", result)
        def timeout(request):
            raise httpx.ReadTimeout("network details that must not reach the transcript", request=request)
        result = await execute_live_tool(call(), enabled=True, transport=httpx.MockTransport(timeout))
        self.assertIn("could not be reached", result["error"])
        self.assertNotIn("network details", result["error"])

    async def test_old_provider_estimate_is_an_explicit_old_snapshot(self):
        body = forecast()
        body["current"]["time"] = (now()-timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M")
        result = await execute_live_tool(call(), enabled=True, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)))
        self.assertNotIn("error", result)
        html = render_block("april-weather", json.dumps(result["component"]["data"]))
        self.assertIn("Current estimate is older than three hours", html)

    def test_registry_is_strict_and_receipts_reject_unsupported_data(self):
        for tool in LIVE_TOOLS[0]["tools"]:
            self.assertTrue(tool["strict"])
            self.assertFalse(tool["parameters"]["additionalProperties"])
            self.assertEqual(set(tool["parameters"]["required"]), set(tool["parameters"]["properties"]))
        self.assertEqual(component_receipt({"component": {"kind": "april-weather", "data": {"temperature": float("nan")}}}), "")
        self.assertEqual(component_receipt({"component": {"kind": "april-action", "data": {}}}), "")

    async def test_receipt_append_preserves_prose_closes_open_fences_and_reports_omissions(self):
        result = await execute_live_tool(call(), enabled=True, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=forecast())))
        receipt = component_receipt(result)
        original = "Retrieved forecast.\n\n```python\nunfinished_code = 1"
        combined = append_component_receipts(original, [receipt], omitted=2)
        self.assertTrue(combined.startswith(original + "\n```\n"))
        self.assertIn("2 additional retrieved information snapshots are not shown", combined)
        from chat import render
        self.assertIn('class="rich-card information-card information-weather"', render(combined))
        pretty = "```april-weather\n" + json.dumps(result["component"]["data"], indent=2, sort_keys=True) + "\n```"
        self.assertEqual(append_component_receipts(pretty, [receipt, receipt]), pretty)
        self.assertEqual(append_component_receipts("Answer", ["```html\n<script>bad</script>\n```"]), "Answer")
        self.assertEqual(append_component_receipts("Answer", [], omitted=True), "Answer")

    def test_live_information_is_read_only_but_not_immutable_or_cacheable(self):
        from tool_parallel import immutable_read_key, read_only_call
        for request in (call(), call("search_locations", query="Bengaluru", country_code="IN")):
            self.assertTrue(read_only_call(request))
            self.assertIsNone(immutable_read_key(request))
        self.assertFalse(read_only_call(call("configure", query="x")))
        self.assertFalse(read_only_call({"namespace": "other", "name": "live_info.weather", "arguments": "{}"}))


if __name__ == "__main__":
    unittest.main()
