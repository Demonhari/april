"""Static diagram semantics and clipboard chart data boundaries."""
import csv
import io
import unittest
import xml.etree.ElementTree as ET
from html import unescape
from html.parser import HTMLParser

from chart_render import render_chart
from diagram import flowchart_svg


def svg_root(value):
    start = value.index("<svg")
    return ET.fromstring(value[start:value.index("</svg>", start)+6])


class NewDiagramTests(unittest.TestCase):
    def test_mindmap_preserves_parent_child_structure_and_labels(self):
        source = "mindmap\n  root((APRIL))\n    Research\n      Sources[Primary sources]\n      Notes\n    Build\n      Tests"
        value = flowchart_svg(source)
        self.assertIsNotNone(value)
        svg_root(value)
        self.assertIn("APRIL → Research", value)
        self.assertIn("Research → Primary sources", value)
        self.assertIn("APRIL → Build", value)
        self.assertIn("Build → Tests", value)
        self.assertNotIn("Notes → Build", value)
        self.assertIn("<ellipse", value)

    def test_mindmap_rejects_multiple_roots_inconsistent_indentation_and_directives(self):
        for source in ("mindmap\n  One\n  Two", "mindmap\n Root\n   Child\n  Broken",
                       "mindmap\n\tRoot", "mindmap\n Root\n  Child:::danger", "mindmap\n Root\n  icon(fa-code)",
                       "mindmap\n Root\n  click A https://example.com", "mindmap\n Root\n" + '\n'.join("  Node"+str(i) for i in range(48))):
            self.assertIsNone(flowchart_svg(source), source[:100])

    def test_quadrant_coordinates_labels_and_safe_tooltips(self):
        source = 'quadrantChart\ntitle Priorities\nx-axis Low effort --> High effort\ny-axis Low impact --> High impact\nquadrant-1 Plan\nquadrant-2 Do first\nquadrant-3 Later\nquadrant-4 Avoid\nFeature A: [0.25, 0.75]\n"<script>" : [0.9, 0.1]'
        value = flowchart_svg(source)
        self.assertIsNotNone(value)
        root = svg_root(value)
        circles = [node for node in root.iter() if node.tag.endswith("circle")]
        self.assertEqual(len(circles), 2)
        self.assertEqual(circles[0].get("cx"), "250.00")
        self.assertEqual(circles[0].get("cy"), "180.00")
        self.assertIn("Feature A: x=0.25, y=0.75", value)
        self.assertNotIn("<script>", value)
        self.assertNotIn("<foreignObject", value)
        self.assertTrue(all(not key.startswith("on") and not key.endswith("href") for node in root.iter() for key in node.attrib))

    def test_quadrant_refuses_invalid_data_or_control(self):
        for value in ("A: [1.01, 0]", "A: [-0.1, 0]", "A: [NaN, 0]", "A: [0.1, Infinity]",
                      "click A https://example.com", "A: [0.1, 0.2]\nA: [0.2, 0.3]",
                      "x-axis Low --> High\nx-axis Low --> High\nA: [0.1, 0.2]"):
            self.assertIsNone(flowchart_svg("quadrantChart\n"+value), value)


class CSVParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.csv = None
    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name == "data-chart-csv":
                self.csv = value


class ChartClipboardTests(unittest.TestCase):
    def test_copy_csv_keeps_numbers_and_escapes_formula_labels(self):
        value = render_chart({"type":"bar", "title":"Data", "labels":["=HYPERLINK(1)", "-label"],
                              "series":[{"name":"@name", "values":[-5, 8.25]}, {"name":"Other", "values":[0, 9]}]})
        parser = CSVParser(); parser.feed(value)
        rows = list(csv.reader(io.StringIO(parser.csv)))
        self.assertEqual(rows, [["Category", "'@name", "Other"], ["'=HYPERLINK(1)", "-5", "0"], ["'-label", "8.25", "9"]])
        root = svg_root(value)
        groups = [node for node in root.iter() if "data-chart-series" in node.attrib]
        self.assertEqual([node.get("data-chart-series") for node in groups], ["0", "1"])
        self.assertIn('data-chart-toggle="1"', value)
        self.assertIn("Axes stay fixed", value)
