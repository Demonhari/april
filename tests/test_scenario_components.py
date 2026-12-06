"""Data-only composition and bounded local parameter calculations."""
from copy import deepcopy
import json
import unittest

from artifacts import ArtifactError
from rich import render_block
from scenario_components import evaluate_scenario, render_scenario, validate_scenario


def scenario():
    return {"title": "Capacity estimate", "description": "Assumes the same rate for every unit.",
            "inputs": [{"id": "units", "label": "Units", "value": 12, "min": 0, "max": 1000, "unit": "items"},
                       {"id": "rate", "label": "Rate", "value": 2.5, "min": 0, "max": 100, "step": .5, "unit": "hours/item"}],
            "outputs": [{"label": "Time", "expression": "units * rate", "unit": "hours", "decimals": 1}]}


class ScenarioTests(unittest.TestCase):
    def test_local_calculation_uses_exact_declared_inputs_without_changing_spec(self):
        spec = scenario(); before = deepcopy(spec)
        result = evaluate_scenario(spec, {"units": 20, "rate": 1.25})
        self.assertEqual(result["outputs"], [{"label": "Time", "value": 25.0, "formatted": "25.0", "unit": "hours"}])
        self.assertEqual(spec, before)
        self.assertIn("not verified", result["note"])
        for values in ({"units": 1}, {"units": 1, "rate": 2, "extra": 3}, {"units": True, "rate": 2},
                       {"units": -1, "rate": 2}, {"units": 1, "rate": float("nan")},
                       {"units": 10 ** 1000, "rate": 2}):
            with self.subTest(values=str(values)[:100]), self.assertRaises(ArtifactError):
                evaluate_scenario(spec, values)

    def test_no_calls_attribute_access_containers_or_hidden_names(self):
        for expression in ("__import__('os').getcwd()", "rate.real", "[units][0]", "rate if units else 0",
                           "sum([units])", "(x for x in [units])", "open('/private')", "missing + 1", "True + units",
                           "'x' * units", "units << 3", "units and rate", "lambda: 1"):
            spec = scenario(); spec["outputs"][0]["expression"] = expression
            with self.subTest(expression=expression), self.assertRaises(ArtifactError):
                validate_scenario(spec)

    def test_supported_arithmetic_is_bounded_and_faults_are_user_visible(self):
        spec = scenario(); spec["outputs"][0]["expression"] = "-(units // 3) + rate % 2 + 2 ** 3"
        self.assertEqual(evaluate_scenario(spec, {"units": 12, "rate": 2.5})["outputs"][0]["value"], 4.5)
        for expression in ("units / 0", "units ** 1000000", "(0 - rate) ** 0.5"):
            spec["outputs"][0]["expression"] = expression
            with self.subTest(expression=expression), self.assertRaises(ArtifactError):
                evaluate_scenario(spec, {"units": 12, "rate": 2.5})

    def test_scenario_markup_escapes_labels_and_has_no_program_or_provider_call(self):
        spec = scenario(); spec["title"] = '<script>alert("owned")</script>'
        spec["inputs"][0]["label"] = '<img src=x onerror="evil()">'
        html = render_scenario(spec)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script", html); self.assertNotIn("<img", html)
        self.assertNotIn("onclick=", html)
        self.assertIn("Choose Calculate", html)
        self.assertIn("Formulas and assumptions", html)

    def test_composition_validates_each_child_and_rejects_actions_or_nesting(self):
        spec = {"title": "Options", "columns": 2, "components": [
            {"kind": "april-card", "data": {"title": "Assumption", "rows": [["Time", "Estimated"]]}},
            {"kind": "april-scenario", "data": scenario()}]}
        html = render_block("april-layout", json.dumps(spec))
        self.assertIn("response-layout-2", html)
        self.assertIn("scenario-block", html)
        for kind in ("april-layout", "april-form", "april-action", "april-artifact", "html"):
            spec["components"][1]["kind"] = kind
            with self.subTest(kind=kind):
                self.assertIsNone(render_block("april-layout", json.dumps(spec)))
        spec["components"][1] = {"kind": "april-scenario", "data": {"inputs": [], "outputs": []}}
        self.assertIsNone(render_block("april-layout", json.dumps(spec)))


if __name__ == "__main__":
    unittest.main()
