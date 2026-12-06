"""Spatial schemas and sensitivity results retain exact supplied data without code."""
from copy import deepcopy
import json
import math
import unittest

from artifacts import ArtifactError
from rich import render_block
from scientific_components import project_points, render_map, render_plot3d, validate_map, validate_plot3d
from scenario_components import sweep_scenario
from tests.test_scenario_components import scenario


MAP = {"title": "Supplied monitoring sites", "description": "Illustrative coordinates supplied for this test; not live observations.",
       "points": [{"label": "North", "latitude": 35.0, "longitude": -80.0, "group": "Field", "detail": "Sample point."},
                  {"label": "South", "latitude": -20.0, "longitude": 30.0, "group": "Lab", "source": {"title": "Source", "url": "https://example.com/source"}}]}
PLOT = {"title": "Coordinate basis", "axes": ["x (m)", "y (m)", "z (m)"], "points": [
        {"x": 0, "y": 0, "z": 0, "label": "Origin"}, {"x": 1, "y": 0, "z": 0, "label": "x", "group": "Axis"},
        {"x": 0, "y": 1, "z": 0, "label": "y", "group": "Axis"}, {"x": 0, "y": 0, "z": 1, "label": "z", "group": "Axis"}],
        "edges": [[0, 1], [0, 2], [0, 3]]}


class ScientificComponentTests(unittest.TestCase):
    def test_coordinate_map_contains_exact_local_values_and_escaped_text(self):
        spec = deepcopy(MAP); spec["points"][0]["label"] = '<img src=x onerror="bad()">'
        before = deepcopy(spec); html = render_map(spec)
        self.assertEqual(spec, before)
        self.assertIn("&lt;img", html); self.assertNotIn("<img", html)
        self.assertIn("35.0", html); self.assertIn("-80.0", html)
        self.assertIn("No roads, map tiles", html)
        self.assertNotIn("<script", html); self.assertNotIn("<iframe", html)
        self.assertNotIn("http://", html)

    def test_maps_reject_invalid_coordinates_remote_resources_and_sensitive_urls(self):
        for value in (True, "12", float("nan"), float("inf"), 91, -(10 ** 1000)):
            spec = deepcopy(MAP); spec["points"][0]["latitude"] = value
            with self.subTest(value=str(value)[:40]), self.assertRaises(ArtifactError): validate_map(spec)
        for url in ("javascript:alert(1)", "https://127.0.0.1/private", "https://example.com/?api_key=secret", "http://example.com"):
            spec = deepcopy(MAP); spec["points"][1]["source"]["url"] = url
            with self.subTest(url=url), self.assertRaises(ArtifactError): validate_map(spec)
        for update in ({"tiles": "https://example.com/tile"}, {"onclick": "run()"}, {"points": [MAP["points"][0]] * 201}):
            with self.assertRaises(ArtifactError): validate_map({**MAP, **update})

    def test_spatial_projection_preserves_equal_scale_and_axes_without_mutating_data(self):
        spec = validate_plot3d(PLOT); before = deepcopy(spec)
        points, project, low, high = project_points(spec, yaw=0, pitch=0)
        self.assertAlmostEqual(points[1][0] - points[0][0], 260)
        self.assertAlmostEqual(points[0][1] - points[2][1], 260)
        self.assertEqual(points[3], points[0])
        rotated, _, _, _ = project_points(spec, yaw=90, pitch=0)
        self.assertAlmostEqual(rotated[0][0] - rotated[3][0], 260)
        self.assertEqual(spec, before)
        self.assertEqual((low, high), ([0, 0, 0], [1, 1, 1]))
        self.assertTrue(all(math.isfinite(value) for point in points for value in point))

    def test_spatial_schema_bounds_indices_and_never_accepts_model_code(self):
        for update in ({"edges": [[0, 4]]}, {"edges": [[0, True]]}, {"edges": [[1, 1]]},
                       {"edges": [[0, 1], [1, 0]]}, {"edges": [[0, 1]] * 601}, {"axes": ["x", "y"]},
                       {"points": [PLOT["points"][0]] * 301}, {"script": "alert(1)"}):
            with self.subTest(update=str(update)[:60]), self.assertRaises(ArtifactError): validate_plot3d({**PLOT, **update})
        for value in (True, float("nan"), 1e10, 10 ** 1000):
            data = deepcopy(PLOT); data["points"][0]["x"] = value
            with self.assertRaises(ArtifactError): validate_plot3d(data)
        data = deepcopy(PLOT); data["axes"][0] = "<script>evil()</script>"
        html = render_plot3d(data)
        self.assertNotIn("<script", html); self.assertIn("&lt;script&gt;", html)
        self.assertIn("Inspect coordinate data", html)

    def test_rich_layout_composes_actual_spatial_blocks_and_invalid_data_falls_back(self):
        html = render_block("april-layout", json.dumps({"title": "Geographic and 3-D views", "columns": 2, "components": [
            {"kind": "april-map", "data": MAP}, {"kind": "april-plot3d", "data": PLOT}]}))
        self.assertIn("map-block", html); self.assertIn("plot3d-block", html)
        self.assertIsNone(render_block("april-plot3d", json.dumps({**PLOT, "script": "bad()"})))

    def test_sweep_calculates_exact_endpoints_holds_other_inputs_and_returns_data_chart(self):
        spec = scenario(); before = deepcopy(spec); values = {"units": 12, "rate": 2.5}
        result = sweep_scenario(spec, values, "units", 0, 20, 5)
        self.assertEqual([row["input"] for row in result["rows"]], [0, 5, 10, 15, 20])
        self.assertEqual([row["outputs"][0]["value"] for row in result["rows"]], [0, 12.5, 25, 37.5, 50])
        self.assertIn("scatter", result["chart"]["type"])
        self.assertIn("View data", result["chart_html"])
        self.assertEqual(spec, before); self.assertEqual(values, {"units": 12, "rate": 2.5})
        self.assertIn("No model or provider", result["note"])

    def test_sweep_rejects_unbounded_samples_invalid_input_and_undefined_domain(self):
        values = {"units": 12, "rate": 2.5}
        for input_id, start, stop, steps in [("missing", 0, 10, 10), ("units", -1, 10, 10), ("units", 0, 1001, 10),
                                             ("units", 10, 1, 10), ("units", 0, 10, 102), ("units", 0, 10, True)]:
            with self.assertRaises(ArtifactError): sweep_scenario(scenario(), values, input_id, start, stop, steps)
        spec = scenario(); spec["outputs"][0]["expression"] = "1 / (units - 10)"
        with self.assertRaisesRegex(ArtifactError, "undefined at Units = 10"):
            sweep_scenario(spec, values, "units", 0, 20, 5)
        spec["outputs"][0]["expression"] = "__import__('os').getcwd()"
        with self.assertRaises(ArtifactError): sweep_scenario(spec, values, "units", 1, 20, 5)

    def test_sweep_handles_maximum_label_sizes_and_duplicate_output_labels(self):
        spec = scenario(); spec["title"] = "T" * 160; spec["inputs"][0]["label"] = "L" * 160
        spec["outputs"][0]["label"] = "O" * 160; spec["outputs"][0]["unit"] = "U" * 40
        spec["outputs"].append(deepcopy(spec["outputs"][0]))
        result = sweep_scenario(spec, {"units": 12, "rate": 2.5}, "units", 0, 20, 2)
        self.assertEqual(len(result["chart"]["series"]), 2)
        self.assertNotEqual(result["chart"]["series"][0]["name"], result["chart"]["series"][1]["name"])


if __name__ == "__main__": unittest.main()
