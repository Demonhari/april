"""Offline route contract, attribution, geometry and native review boundaries."""
import json
import unittest

import httpx

from chat import ChatError
from live_information import append_component_receipts, component_receipt, execute_live_tool
from rich import render_block
from tests.test_information_connections import Host
from tests.test_information_providers import call

STOPS = [{"name": "Start", "longitude": 8.681495, "latitude": 49.41461},
         {"name": "Finish", "longitude": 8.686507, "latitude": 49.41943}]


def payload(count=3):
    return {"type": "FeatureCollection", "features": [{"type": "Feature",
        "geometry": {"type": "LineString", "coordinates": [[8.681495 + i * .00001, 49.41461 + i * .00001] for i in range(count)]},
        "properties": {"summary": {"distance": 1200.5, "duration": 840}, "way_points": [0, count - 1],
            "segments": [{"steps": [{"instruction": "Head <east> & continue", "distance": 1200.5, "duration": 840}]}]}}]}


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def run_route(self, data=None, args=None, **options):
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=payload() if data is None else data, headers={"content-type": "application/geo+json"})
        result = await execute_live_tool(call("route", **(args or {"profile": "foot-walking", "stops": STOPS})), enabled=True,
            credential="private-route-key", transport=httpx.MockTransport(handler), **options)
        return result, requests

    async def test_fixed_current_endpoint_exact_post_headers_and_rendered_receipt(self):
        result, requests = await self.run_route()
        self.assertNotIn("error", result)
        request = requests[0]
        self.assertEqual(str(request.url), "https://api.heigit.org/openrouteservice/v2/directions/foot-walking/geojson")
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.headers["Authorization"], "private-route-key")
        self.assertEqual(json.loads(request.content), {"coordinates": [[r["longitude"], r["latitude"]] for r in STOPS],
            "instructions": True, "language": "en", "units": "m", "geometry_simplify": False})
        card = result["component"]["data"]
        self.assertEqual((card["distance_m"], card["duration_s"]), (1200.5, 840))
        html = render_block("april-route", json.dumps(card))
        self.assertIn("&lt;east&gt; &amp; continue", html)
        self.assertIn("OpenStreetMap", html)
        self.assertIn("live traffic", html)
        self.assertIn("<polyline", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("private-route-key", json.dumps(result))
        receipt = component_receipt(result)
        self.assertIn("```april-route", receipt)
        self.assertEqual(append_component_receipts("Route", [receipt, receipt]).count("```april-route"), 1)

    async def test_bounded_simplification_preserves_stop_markers_and_discloses_omission(self):
        body = payload(1000)
        body["features"][0]["properties"]["segments"][0]["steps"] *= 130
        result, _ = await self.run_route(body)
        card = result["component"]["data"]
        self.assertEqual(len(card["geometry"]), 400)
        self.assertEqual(card["waypoints"], [0, 399])
        self.assertTrue(card["geometry_simplified"])
        self.assertEqual((len(card["steps"]), card["omitted_steps"]), (120, 10))
        self.assertEqual(card["geometry"][-1], body["features"][0]["geometry"]["coordinates"][-1])

    async def test_invalid_request_never_reaches_network_and_invalid_result_has_no_card(self):
        for args in ({"profile": "transit", "stops": STOPS}, {"profile": "foot-walking", "stops": STOPS[:1]},
                     {"profile": "driving-car", "stops": [{**STOPS[0], "latitude": True}, STOPS[1]]}):
            result, requests = await self.run_route(args=args)
            self.assertIn("error", result)
            self.assertEqual(requests, [])
        bad = []
        for key, value in (("summary", {"distance": -1, "duration": 2}), ("way_points", [0, 100]), ("segments", [])):
            body = payload(); body["features"][0]["properties"][key] = value; bad.append(body)
        for body in bad:
            result, _ = await self.run_route(body)
            self.assertIn("error", result)
            self.assertNotIn("component", result)
        result, _ = await self.run_route()
        data = result["component"]["data"]
        data["geometry"][1] = [True, 1]
        self.assertIsNone(render_block("april-route", json.dumps(data)))

    async def test_native_review_decline_and_credential_rotation_send_no_request(self):
        host = Host()
        host.information_connections.connect(host.owner, "openrouteservice", "private-route-key")
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, json=payload())
        async def run():
            return await host._execute_information_tool("owner-a", call("route", profile="foot-walking", stops=STOPS), enabled=True,
                transport=httpx.MockTransport(handler))
        host.approve = False
        self.assertIn("declined", (await run())["error"])
        self.assertEqual(requests, [])
        self.assertIn('"longitude": 8.681495', host.reviews[0][1])
        self.assertNotIn("private-route-key", host.reviews[0][1])
        host.approve = True
        host.on_review = lambda: host.information_connections.connect("owner-a", "openrouteservice", "rotated-route-key")
        with self.assertRaises(ChatError):
            await run()
        self.assertEqual(requests, [])
        host.on_review = None
        self.assertNotIn("error", await run())
        self.assertEqual(len(requests), 1)

    async def test_redirect_and_provider_errors_do_not_retry(self):
        for status in (302, 401, 429, 500):
            requests = []
            def handler(request):
                requests.append(request)
                return httpx.Response(status, headers={"Location": "https://other.example/"})
            result = await execute_live_tool(call("route", profile="driving-car", stops=STOPS), enabled=True,
                credential="private-route-key", transport=httpx.MockTransport(handler))
            self.assertIn("error", result)
            self.assertEqual(len(requests), 1)
