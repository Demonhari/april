import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from rich import render_block


def checked(hours=0):
    return (datetime.now(timezone.utc)-timedelta(hours=hours)).replace(microsecond=0).isoformat()


def source(url="https://example.com/research", hours=0):
    return {"title": "Original source", "url": url, "checked_at": checked(hours)}


class Elements(HTMLParser):
    def __init__(self, text):
        super().__init__(); self.elements = []; self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class InformationComponentTests(unittest.TestCase):
    def render(self, kind, data):
        return render_block(kind, json.dumps(data))

    def test_place_maps_and_directions_are_fixed_deliberate_https_links(self):
        data = {"title": "Nearby evidence", "transport": "walking", "places": [{"name": '<img src=x onerror="bad()">',
                "address": "A & B, Main Street", "latitude": 12.97, "longitude": 77.59, "source": source()}]}
        html = self.render("april-places", data)
        self.assertIsNotNone(html)
        self.assertIn("&lt;img", html)
        self.assertIn("No device location is read", html)
        links = [attrs["data-external-url"] for _, attrs in Elements(html).elements if "data-external-url" in attrs]
        maps = [urlsplit(value) for value in links if urlsplit(value).hostname == "maps.apple.com"]
        self.assertEqual(len(maps), 2)
        self.assertEqual(parse_qs(maps[0].query)["ll"], ["12.97,77.59"])
        self.assertEqual(parse_qs(maps[1].query), {"daddr": ["12.97,77.59"], "dirflg": ["w"]})
        self.assertTrue(all(tag not in {"script", "iframe", "img", "link", "style"} for tag, _ in Elements(html).elements))
        self.assertFalse(any(key.startswith("on") or key in {"src", "href", "style"} for _, attrs in Elements(html).elements for key in attrs))

    def test_map_input_rejects_missing_coords_nonfinite_and_unsupported_actions(self):
        place = {"name": "Place", "latitude": 12, "longitude": 77, "source": source()}
        cases = [{**place, "latitude": float("nan")}, {**place, "longitude": 181}, {**place, "latitude": True},
                 {"name": "Place", "latitude": 12, "source": source()}, {"name": "Place", "source": source()},
                 {**place, "action": "share-location"}, {**place, "directions_url": "https://attacker.example"}]
        for item in cases:
            self.assertIsNone(self.render("april-places", {"title": "Places", "places": [item]}))

    def test_product_comparison_preserves_values_prices_and_gaps(self):
        data = {"title": "Camera comparison", "criteria": ["Weight", "Battery test"], "products": [
            {"name": "A", "values": ["450 g", "Not available"], "price": {"amount": 1200, "currency": "USD"}, "source": source(hours=49)},
            {"name": "B", "values": ["510 g", "300 shots under stated test"], "summary": "Quoted facts; verify current stock.", "source": source("https://maker.example/specs")}]}
        html = self.render("april-products", data)
        self.assertIn("USD 1,200.00", html)
        self.assertIn("Not available", html)
        self.assertIn("Older snapshot", html)
        self.assertNotIn("<img", html)
        bad = copy.deepcopy(data); bad["products"][0]["values"].append("Unmatched criterion")
        self.assertIsNone(self.render("april-products", bad))
        bad = copy.deepcopy(data); bad["products"][0]["price"]["amount"] = -1
        self.assertIsNone(self.render("april-products", bad))
        bad = copy.deepcopy(data); bad["products"][0]["price"]["currency"] = "USD<script>"
        self.assertIsNone(self.render("april-products", bad))

    def test_image_references_never_load_remote_pixels_or_imply_a_license(self):
        data = {"title": "Image sources", "images": [{"title": "Reference", "alt": "Reported image description",
                "image_url": "https://images.example/reference.jpg", "source": source(), "review_note": "Source caption inspected; pixels not reviewed."}]}
        html = self.render("april-images", data)
        self.assertIn("Source caption inspected; pixels not reviewed.", html)
        self.assertIn("Open image", html)
        self.assertIn("usage rights", html)
        self.assertFalse(any(tag in {"img", "picture", "video", "iframe", "object"} for tag, _ in Elements(html).elements))
        for url in ["javascript:alert(1)", "file:///etc/passwd", "data:image/png;base64,AA==", "https://127.0.0.1/x",
                    "https://user:pass@example.com/x", "https://local.internal/x", "https://example.com/?token=secret"]:
            bad = copy.deepcopy(data); bad["images"][0]["image_url"] = url
            self.assertIsNone(self.render("april-images", bad), url)
            bad = copy.deepcopy(data); bad["images"][0]["source"]["url"] = url
            self.assertIsNone(self.render("april-images", bad), url)

    def test_market_quote_requires_source_time_and_currency_and_never_claims_streaming(self):
        data = {"title": "Market snapshot", "quotes": [{"symbol": "EXM", "name": "Example", "price": 123.45, "currency": "USD",
                "as_of": checked(hours=2), "change": -1.2, "change_percent": -0.96, "exchange": "Reported exchange", "source": source(hours=2)}]}
        html = self.render("april-market", data)
        self.assertIn("USD 123.45", html)
        self.assertIn("not a real-time price feed", html)
        self.assertIn("Older snapshot", html)
        for value in (True, float("inf"), -1):
            bad = copy.deepcopy(data); bad["quotes"][0]["price"] = value
            self.assertIsNone(self.render("april-market", bad))
        bad = copy.deepcopy(data); bad["quotes"][0]["as_of"] = checked()
        self.assertIsNone(self.render("april-market", bad))

    def test_sports_distinguishes_scheduled_live_and_final_and_requires_both_scores(self):
        row = {"competition": "Example league", "home": "Home", "away": "Away", "start": checked(hours=1),
               "status": "live", "home_score": 2, "away_score": 1, "source": source(hours=2)}
        html = self.render("april-sports", {"title": "Scores", "events": [row]})
        self.assertIn("In progress at source check", html)
        self.assertIn("2 : 1", html)
        self.assertIn("Older snapshot", html)
        scheduled = {k: v for k, v in row.items() if not k.endswith("_score")}
        scheduled.update(status="scheduled", start=checked(hours=-24))
        self.assertIn("Scheduled", self.render("april-sports", {"title": "Next game", "events": [scheduled]}))
        for bad in ({**row, "status": "scheduled"}, {**row, "home_score": True}, {**row, "status": "invented"},
                    {k: v for k, v in row.items() if k != "away_score"}):
            self.assertIsNone(self.render("april-sports", {"title": "Bad", "events": [bad]}))

    def test_source_timestamps_require_offsets_and_cannot_be_future_claims(self):
        for value in ("today", "2026-12-06", "2026-12-06T09:00", "2026-13-06T09:00Z", checked(hours=-24)):
            data = {"title": "Image", "images": [{"title": "Image", "alt": "Text", "image_url": "https://images.example/a",
                    "source": {**source(), "checked_at": value}}]}
            self.assertIsNone(self.render("april-images", data), value)

    def test_research_coverage_counterevidence_stances_and_timeline_statuses_are_visible(self):
        coverage = {"question": "Does the evidence support the outcome?", "checked": ["Original study"],
                    "missing": ["Independent replication"], "method": "Reviewed supplied sources", "as_of": checked()}
        data = {"title": "Evidence", "coverage": coverage, "claims": [{"claim": "An effect is reported", "status": "conflicting",
                "assessment": "Sources disagree about the effect.", "counterevidence": "A second source did not replicate it.",
                "next_check": "Compare populations and definitions.", "sources": [
                    {**source(), "stance": "supports"}, {**source("https://second.example/report"), "stance": "challenges"}]}]}
        html = self.render("april-evidence", data)
        for value in ("Independent replication", "Counterevidence", "Challenges the claim", "To resolve:", "Source checked", "1 checked · 1 gaps"):
            self.assertIn(value, html)
        timeline = {"title": "Research timeline", "coverage": coverage, "events": [
            {"when": "2025", "end": "2026", "title": "Study", "status": "reported", "source": source()},
            {"when": "2027", "title": "Replication", "status": "planned", "category": "Follow-up"}]}
        html = self.render("april-timeline", timeline)
        self.assertIn('data-timeline-status="planned"', html)
        self.assertIn('class="timeline-filter"', html)
        self.assertIn("2025 – 2026", html)
        bad = copy.deepcopy(data); bad["claims"][0]["sources"][1]["url"] = bad["claims"][0]["sources"][0]["url"]
        self.assertIsNone(self.render("april-evidence", bad))
        bad = copy.deepcopy(data); bad["claims"][0]["sources"][0]["stance"] = "certainly_proven"
        self.assertIsNone(self.render("april-evidence", bad))
        bad = copy.deepcopy(timeline); bad["coverage"]["missing"] = "all"
        self.assertIsNone(self.render("april-timeline", bad))


if __name__ == "__main__":
    unittest.main()
