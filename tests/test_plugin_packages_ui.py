"""Package UX and accessible browser labels in a real offline Chromium page."""
import test_ui_workspace as base_ui
from browser_tools import _CONTROL_INFO


class PluginPackageUITests(base_ui.BrowserHarness):
    def setUp(self):
        super().setUp()
        self.page.evaluate("""() => {
          window.packageManifest={schema_version:1,id:'personal.research',version:'1.0.0',name:'Research <img src=x onerror=alert(1)>',description:'Local package',instructions:'Inspect actual evidence.',extensions:[],providers:[]};
          window.packageReview={review_id:'review1',manifest:packageManifest,digest:'a'.repeat(64),expected_revision:0,previous_version:null,changed_fields:['instructions'],skill_status:'new',notice:'Local instruction skill only.'};
          window.packageRows=[];const base=window.pywebview.api;
          window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
            if(['plugin_packages_list','review_plugin_package','install_plugin_package'].includes(name))uiCalls.push({name,args});
            if(name==='plugin_packages_list')return {value:structuredClone(packageRows)};
            if(name==='review_plugin_package')return {value:structuredClone(packageReview)};
            if(name==='install_plugin_package'){const row={id:packageManifest.id,manifest:packageManifest,revision:1,skill_status:'managed',readiness:{extensions:[],providers:[],notice:'Local configuration only.'}};packageRows=[row];return {value:structuredClone(row)};}
            return base[name](...args);
          }});
        }""")
    def open_packages(self):
        self.page.locator("#capabilities").click();self.page.locator("#plugin-packages-open").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='plugin_packages_list')")
    def test_import_is_reviewed_and_installed_without_connecting_or_selecting_tools(self):
        self.open_packages();self.page.locator("#plugin-package-import").click()
        self.page.locator("#plugin-package-install").wait_for()
        self.assertIn("Inspect actual evidence",self.page.locator("#plugin-package-review").text_content())
        self.assertEqual(self.page.locator("#plugin-package-review img").count(),0)
        self.assertEqual(self.page.evaluate("uiCalls.filter(call=>call.name==='install_plugin_package').length"),0)
        self.page.locator("#plugin-package-install").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='install_plugin_package') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(call=>call.name==='install_plugin_package').args"),["review1"])
        self.assertEqual(self.page.evaluate("uiCalls.filter(call=>['connect_extension','connect_oauth_extension','set_extension_tools','send'].includes(call.name)).length"),0)
        self.assertEqual(self.page.evaluate("genOptions().skills"),[])
    def test_account_change_clears_review_and_edited_skill_blocks_update(self):
        self.page.evaluate("packageReview.skill_status='locally_edited'")
        self.open_packages();self.page.locator("#plugin-package-import").click()
        self.page.locator("#plugin-package-install").wait_for()
        self.assertTrue(self.page.locator("#plugin-package-install").is_disabled())
        self.page.evaluate("() => {uiState.email='other@example.invalid';return refreshState();}")
        self.assertFalse(self.page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
        self.assertTrue(self.page.locator("#plugin-package-review").evaluate("node=>node.hidden"))
        self.assertEqual(self.page.locator("#plugin-package-review").text_content(),"")
    def test_browser_labels_include_associated_text_and_inherited_disabled_state(self):
        self.page.evaluate("""() => {const root=document.createElement('div');root.id='control-fixture';root.innerHTML='<label for="normal-field">Destination city</label><input id="normal-field"><span id="aria-name">Search routes</span><button id="named-button" aria-labelledby="aria-name">Go</button><fieldset disabled><button id="inherited-disabled">Save</button></fieldset>';document.body.append(root);}""")
        self.assertEqual(self.page.locator("#normal-field").evaluate(_CONTROL_INFO)["label"],"Destination city")
        self.assertEqual(self.page.locator("#named-button").evaluate(_CONTROL_INFO)["label"],"Search routes")
        self.assertTrue(self.page.locator("#inherited-disabled").evaluate(_CONTROL_INFO)["disabled"])


class VoiceEndingUITests(base_ui.BrowserHarness):
    def test_manual_turns_hold_text_without_automatic_send(self):
        self.page.locator("#voice-open").click()
        self.page.locator("#voice-endpointing").select_option("manual")
        self.page.locator("#voice-start").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='start_voice') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(call=>call.name==='start_voice').args[6]"),"manual")
        self.page.evaluate("() => {uiState.capabilities.voice={available:true,active:true,state:'holding',text:'Review my words',locale:'en-US',endpointing:'manual'};return refreshState();}")
        self.assertFalse(self.page.locator("#voice-finish").is_disabled())
        self.assertIn("recognition paused",self.page.locator("#voice-status").text_content())
        self.assertEqual(self.page.evaluate("uiCalls.filter(call=>call.name==='finish_voice_utterance').length"),0)
        self.page.locator("#voice-finish").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='finish_voice_utterance')")
