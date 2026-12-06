"""Real offline browser interactions for provider setup and coordinate views."""
import json

from rich import render_block
from tests.test_information_components import source
from tests.test_ui_workspace import BrowserHarness


MOCK = r'''
const informationBase = window.pywebview.api;
window.pywebview.api = new Proxy(informationBase, {get:(target,name)=>{
 if(!['info_provider_status','info_provider_connect','info_provider_disconnect','info_provider_check'].includes(name)) return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==='info_provider_status')return {value:{providers:[{provider:'finnhub',label:'Finnhub',connected:true,scope:'US quote reads',last_check:null}],note:'Stored status only. No provider request.'}};
  if(name==='info_provider_connect')return {value:{connected:true,note:'Credential saved in native secure storage.'}};
  if(name==='info_provider_disconnect')return {value:{connected:false}};
  return {value:{live_verified:true,note:'Approved sample read succeeded.',checked_at:'2026-12-06T12:00:00+00:00'}};
 };
}});
'''


class InformationProviderBrowserTests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def open_settings(self):
        self.page.evaluate("document.getElementById('connections-dialog').showModal()")

    def test_opening_settings_does_not_probe_and_native_connect_has_no_token_field(self):
        requests = []
        self.page.on("request", lambda request: requests.append(request.url))
        self.open_settings()
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name.startsWith('info_provider_')).length"), 0)
        self.assertEqual(self.page.locator("#information-provider-settings input").count(), 0)
        self.page.locator("#information-provider-status").click()
        self.page.wait_for_function("document.getElementById('information-provider-result').textContent.includes('Stored status only')")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='info_provider_check').length"), 0)
        self.page.locator("#information-provider-connect").click()
        self.page.wait_for_function("document.getElementById('information-provider-result').textContent.includes('Credential saved')")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='info_provider_connect').args"), ["finnhub"])
        self.assertEqual(requests, [])

    def test_delayed_provider_check_cannot_render_into_another_account(self):
        self.open_settings()
        self.page.evaluate("uiHoldActions=['info_provider_check']")
        self.page.locator("#information-provider-check").click()
        self.page.wait_for_function("!!uiPendingActions.info_provider_check")
        self.assertTrue(self.page.locator("#information-provider").is_disabled())
        self.page.evaluate("async()=>{uiState.email='other@example.invalid';await refreshState();}")
        self.page.evaluate("uiPendingActions.info_provider_check({value:{live_verified:true,note:'Old account private result'}})")
        self.page.wait_for_function("!document.getElementById('information-provider-check').disabled")
        self.assertEqual(self.page.locator("#information-provider-result").text_content(), "")

    def test_coordinates_zoom_pan_reset_without_network_or_bridge_calls(self):
        requests = []
        self.page.on("request", lambda request: requests.append(request.url))
        html = render_block("april-places", json.dumps({"title": "Place coordinates", "places": [
            {"name": "North", "latitude": 14, "longitude": 77, "source": source()},
            {"name": "South", "latitude": 12, "longitude": 76, "source": source()}]}))
        self.page.evaluate("html=>{uiState.messages=[{id:99,role:'assistant',body:'Places',html,status:'complete',attachments:[]}];return refreshState();}", html)
        self.page.locator(".information-coordinate-overview summary").click()
        svg = self.page.locator(".information-coordinate-overview svg")
        before = svg.get_attribute("viewBox")
        self.page.get_by_role("button", name="Zoom in", exact=True).click()
        self.assertNotEqual(svg.get_attribute("viewBox"), before)
        zoomed = svg.get_attribute("viewBox")
        self.page.get_by_role("button", name="Pan right", exact=True).click()
        self.assertNotEqual(svg.get_attribute("viewBox"), zoomed)
        self.page.get_by_role("button", name="Reset", exact=True).click()
        self.assertEqual([float(v) for v in svg.get_attribute("viewBox").split()], [0, 0, 600, 280])
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='open_link').length"), 0)
        self.assertEqual(requests, [])
