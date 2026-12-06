"""Spatial controls stay local; sample calculations are explicit and race-safe."""
import json

from rich import render_block
from scenario_components import sweep_scenario
from tests.test_scientific_components import MAP, PLOT
from tests.test_scenario_components import scenario
from tests.test_ui_workspace import BrowserHarness

MESSAGES = [{"id": 71, "role": "assistant", "body": "Local interactive data.", "status": "complete", "attachments": [],
             "html": render_block("april-map", json.dumps(MAP)) + render_block("april-plot3d", json.dumps(PLOT)) + render_block("april-scenario", json.dumps(scenario()))}]
RESULT = sweep_scenario(scenario(), {"units": 12, "rate": 2.5}, "units", 0, 20, 5)
MOCK = r'''
uiState.capabilities.account_scope="spatial-owner-a";
uiState.messages=SPATIAL_MESSAGES;
window.spatialSweep=SPATIAL_RESULT;
const beforeSpatialApi=window.pywebview.api;
window.pywebview.api=new Proxy(beforeSpatialApi,{get:(target,name)=>{
 if(name!=="sweep_scenario")return target[name];
 return async(...args)=>{uiCalls.push({name,args:structuredClone(args)});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  return {value:structuredClone(spatialSweep)};
 };
}});
'''.replace("SPATIAL_MESSAGES", json.dumps(MESSAGES)).replace("SPATIAL_RESULT", json.dumps(RESULT))


class ScientificBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def test_map_filter_fit_and_coordinate_inspection_are_local(self):
        page = self.page; section = page.locator(".map-block")
        section.get_by_label("Group", exact=True).select_option("Field")
        page.wait_for_function("document.querySelectorAll('.map-block svg circle').length===1")
        section.get_by_role("button", name="Fit visible points", exact=True).click()
        section.get_by_label("Inspect point", exact=True).select_option("0")
        self.assertIn("Latitude 35", section.locator(".spatial-selection").inner_text())
        self.assertAlmostEqual(float(section.locator('circle[data-point="0"]').get_attribute("cx")), 360)
        self.assertFalse(page.evaluate("uiCalls.some(c=>['open_link','send','evaluate_scenario','sweep_scenario'].includes(c.name))"))
        page.evaluate("snapshot='';paintMessages()")
        self.assertEqual(section.get_by_label("Group", exact=True).input_value(), "Field")
        self.assertEqual(section.get_by_label("Inspect point", exact=True).input_value(), "0")

    def test_map_link_uses_only_the_explicitly_selected_coordinates(self):
        page = self.page; section = page.locator(".map-block")
        section.get_by_label("Inspect point", exact=True).select_option("0")
        link = section.get_by_role("button", name="Open coordinates in OpenStreetMap")
        self.assertEqual(link.get_attribute("data-external-url"), "https://www.openstreetmap.org/?mlat=35&mlon=-80#map=14/35/-80")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='open_link')"))

    def test_spatial_rotation_changes_projection_and_preserves_exact_coordinates(self):
        page = self.page; section = page.locator(".plot3d-block")
        page.wait_for_selector('.plot3d-block circle[role="button"]')
        original = section.locator('circle[data-point="1"]').get_attribute("cx")
        section.get_by_label("Rotation", exact=True).evaluate("node=>{node.value='80';node.dispatchEvent(new Event('input',{bubbles:true}))}")
        page.wait_for_function("document.querySelector('.plot3d-block circle[data-point=\"1\"]').getAttribute('cx')!==" + json.dumps(original))
        section.get_by_label("Inspect point", exact=True).select_option("1")
        self.assertIn("x (m): 1", section.locator(".spatial-selection").inner_text())
        section.get_by_role("button", name="Reset view", exact=True).click()
        self.assertEqual(section.get_by_label("Rotation", exact=True).input_value(), "35")
        self.assertFalse(page.evaluate("uiCalls.some(c=>['open_link','send','evaluate_scenario','sweep_scenario'].includes(c.name))"))

    def test_sweep_sends_only_current_declared_values_to_local_bridge(self):
        page = self.page; section = page.locator(".scenario-sweep")
        section.locator("summary").click()
        section.get_by_label("Sweep start", exact=True).fill("0")
        section.get_by_label("Sweep stop", exact=True).fill("20")
        section.get_by_label("Samples", exact=True).fill("5")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='sweep_scenario')"))
        section.get_by_role("button", name="Calculate sweep", exact=True).click()
        page.wait_for_function("document.querySelector('.sweep-result').textContent.includes('5 evenly spaced samples')")
        args = page.evaluate("uiCalls.find(c=>c.name==='sweep_scenario').args")
        self.assertEqual(args[1:], [{"units": 12, "rate": 2.5}, "units", 0, 20, 5])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_late_sweep_does_not_overwrite_newer_input(self):
        page = self.page; section = page.locator(".scenario-sweep")
        page.evaluate("uiHoldActions.push('sweep_scenario')")
        section.locator("summary").click(); section.get_by_role("button", name="Calculate sweep", exact=True).click()
        page.wait_for_function("!!uiPendingActions.sweep_scenario")
        section.get_by_label("Sweep stop", exact=True).fill("30")
        page.evaluate("uiPendingActions.sweep_scenario({value:structuredClone(spatialSweep)})")
        page.wait_for_function("!uiPendingActions.sweep_scenario")
        self.assertIn("Inputs changed", section.locator(".sweep-result").inner_text())
        self.assertNotIn("5 evenly spaced", section.locator(".sweep-result").inner_text())
