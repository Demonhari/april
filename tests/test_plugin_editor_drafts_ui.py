"""Offline browser interaction tests for draft saving, resuming and isolation."""
import test_ui_workspace as base_ui


class PluginDraftUITests(base_ui.BrowserHarness):
    def setUp(self):
        super().setUp()
        self.page.evaluate("""() => {
          window.savedPluginDrafts=[];window.installedPluginPackages=[];window.delayPluginSave=false;const previous=window.pywebview.api;
          window.pywebview.api=new Proxy(previous,{get:(target,name)=>{
            if(!['plugin_packages_list','plugin_drafts_list','plugin_draft_get','save_plugin_draft','review_plugin_draft'].includes(name))return target[name];
            return async(...args)=>{
              uiCalls.push({name,args:structuredClone(args)});
              if(name==='plugin_packages_list')return {value:structuredClone(installedPluginPackages)};
              if(name==='plugin_drafts_list')return {value:structuredClone(savedPluginDrafts)};
              if(name==='plugin_draft_get')return {value:structuredClone(savedPluginDrafts.find(row=>row.id===args[0]))};
              if(name==='save_plugin_draft'){
                if(delayPluginSave)await new Promise(resolve=>window.releasePluginSave=resolve);
                const row={id:args[1]||'draft1',revision:args[2]+1,manifest:args[0],name:args[0].name,package_id:args[0].id,version:args[0].version,valid:false,validation_error:'Complete the package ID and instructions.'};
                savedPluginDrafts=[row];return {value:structuredClone(row)};
              }
              return {value:{review_id:'native-review',manifest:args[0],digest:'a'.repeat(64),previous_version:'1.0.0',changed_fields:['instructions'],field_changes:[{field:'instructions',before:'Old <img src=x>',after:args[0].instructions}],skill_status:'managed',notice:'Local instruction skill only.'}};
            };
          }});
        }""")

    def open_packages(self):
        self.page.locator("#capabilities").click()
        self.page.locator("#plugin-packages-open").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='plugin_drafts_list')&&!localBusy")

    def test_incomplete_form_saves_resumes_and_review_shows_exact_changes(self):
        self.open_packages()
        self.page.locator("#plugin-package-create").click()
        self.page.locator("#plugin-draft-id").fill("personal.")
        self.page.locator("#plugin-draft-name").fill("My draft")
        self.page.locator("#plugin-draft-save").click()
        self.page.wait_for_function("savedPluginDrafts.length===1&&!localBusy&&!document.querySelector('#plugin-draft-save').disabled")
        self.assertIn("Draft saved", self.page.locator("#plugin-package-status").text_content())
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>['install_plugin_package','connect_extension','set_extension_tools','send'].includes(c.name)).length"), 0)
        self.page.locator("#plugin-packages-close").click()
        self.open_packages()
        self.page.locator("#plugin-saved-draft-list").get_by_role("button", name="Resume draft", exact=True).click()
        self.page.wait_for_function("document.querySelector('#plugin-draft-id').value==='personal.'")
        self.page.locator("#plugin-draft-id").fill("personal.research")
        self.page.locator("#plugin-draft-version").fill("2.0.0")
        self.page.locator("#plugin-draft-instructions").fill("New <img src=x onerror=alert(1)> instructions")
        self.page.locator("#plugin-draft-review").click()
        self.page.locator("#plugin-package-install").wait_for()
        self.page.locator("#plugin-package-review").get_by_text("Inspect exact field changes", exact=True).click()
        self.assertIn("Old <img src=x>", self.page.locator("#plugin-package-review").text_content())
        self.assertIn("New <img src=x onerror=alert(1)> instructions", self.page.locator("#plugin-package-review").text_content())
        self.assertEqual(self.page.locator("#plugin-package-review img").count(), 0)
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='install_plugin_package').length"), 0)
        self.page.locator("#plugin-draft-save").click()
        self.page.wait_for_function("savedPluginDrafts[0].revision===2&&!localBusy")
        self.assertTrue(self.page.locator("#plugin-package-review").evaluate("node=>node.hidden"))
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='save_plugin_draft').at(-1).args.slice(1)"), ["draft1", 1])

    def test_unsaved_close_requires_save_or_discard_and_late_save_does_not_cross_account(self):
        self.open_packages()
        self.page.locator("#plugin-package-create").click()
        self.page.locator("#plugin-draft-name").fill("Private draft")
        self.page.locator("#plugin-packages-close").click()
        self.assertTrue(self.page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
        self.assertIn("Discard changes", self.page.locator("#plugin-package-status").text_content())
        self.page.evaluate("delayPluginSave=true")
        self.page.locator("#plugin-draft-save").click()
        self.page.wait_for_function("typeof releasePluginSave==='function'")
        self.page.evaluate("()=>{uiState.email='other@example.invalid';return refreshState();}")
        self.page.evaluate("releasePluginSave()")
        self.page.wait_for_function("!localBusy")
        self.assertFalse(self.page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#plugin-draft-name").input_value(), "")
        self.assertEqual(self.page.locator("#plugin-saved-draft-list").text_content(), "")

    def test_pending_save_blocks_recommendation_removal_and_keeps_saved_identity(self):
        page=self.page;self.open_packages()
        page.locator("#plugin-package-create").click()
        page.locator("#plugin-draft-id").fill("personal.research")
        page.locator("#plugin-draft-name").fill("Research draft")
        page.locator("#plugin-draft-instructions").fill("Use only the selected sources.")
        page.locator("#plugin-draft-add-connection").click()
        card=page.locator("#plugin-draft-extensions > section")
        card.locator('[data-draft-field="id"]').fill("sources")
        card.locator('[data-draft-field="name"]').fill("Research sources")
        card.locator('[data-draft-field="endpoint"]').fill("https://sources.example.test/mcp")
        remove=card.get_by_role("button",name="Remove recommendation",exact=True)
        page.evaluate("delayPluginSave=true")
        page.locator("#plugin-draft-save").click()
        page.wait_for_function("typeof releasePluginSave==='function'")
        self.assertTrue(remove.is_disabled())
        # Exercise the handler guard as well as the disabled DOM control. An
        # already-dispatched handler must not invalidate this save's response.
        self.assertTrue(remove.evaluate("button=>{button.onclick();return button.isConnected;}"))
        self.assertEqual(card.count(),1)
        page.evaluate("()=>{delayPluginSave=false;releasePluginSave();}")
        page.wait_for_function("savedPluginDrafts.length===1&&!localBusy&&!document.querySelector('#plugin-draft-save').disabled&&document.querySelector('#plugin-draft-note').textContent.includes('Revision 1')")
        self.assertEqual(card.count(),1)
        self.assertEqual(page.evaluate("savedPluginDrafts[0].manifest.extensions[0].id"),"sources")
        page.locator("#plugin-draft-name").fill("Updated research draft")
        page.locator("#plugin-draft-save").click()
        page.wait_for_function("savedPluginDrafts[0].revision===2&&!localBusy&&!document.querySelector('#plugin-draft-save').disabled")
        self.assertEqual(page.evaluate("uiCalls.filter(call=>call.name==='save_plugin_draft').at(-1).args.slice(1)"),["draft1",1])
        self.assertEqual(page.evaluate("savedPluginDrafts[0].id"),"draft1")
        self.assertIn("Revision 2",page.locator("#plugin-draft-note").text_content())

    def test_installed_setup_navigation_preserves_unsaved_editor_changes(self):
        page=self.page
        page.evaluate("""() => {
          const connection={id:'sources',name:'Research sources',endpoint:'https://sources.example.test/mcp',authentication:'none',tools:['search']};
          const connected={...connection,id:'linked',name:'Linked sources',endpoint:'https://linked.example.test/mcp'};
          installedPluginPackages=[{
            manifest:{schema_version:1,id:'personal.installed',version:'1.0.0',name:'Installed research',description:'Installed instructions',instructions:'Use selected sources.',extensions:[connection,connected],providers:['linear']},
            revision:1,skill_status:'managed',readiness:{
              extensions:[{...connection,state:'not_connected',missing_tools:['search'],disabled_tools:[],connection_id:null},{...connected,state:'ready',missing_tools:[],disabled_tools:[],connection_id:'existing-link'}],
              providers:[{id:'linear',connected:false}],notice:'Connections require separate setup.'
            }
          }];
        }""")
        self.open_packages()
        page.locator("#plugin-package-create").click()
        page.locator("#plugin-draft-name").fill("Unsaved workflow")
        page.locator("#plugin-draft-instructions").fill("Keep this unfinished instruction text.")
        installed=page.locator("#plugin-package-list")
        for label in ("Set up connection","Review allowed tools","Open provider setup"):
            with self.subTest(navigation=label):
                installed.get_by_role("button",name=label,exact=True).click()
                self.assertTrue(page.locator("#plugin-packages-dialog").evaluate("node=>node.open"))
                self.assertEqual(page.locator("#plugin-draft-name").input_value(),"Unsaved workflow")
                self.assertEqual(page.locator("#plugin-draft-instructions").input_value(),"Keep this unfinished instruction text.")
                self.assertIn("Save this draft",page.locator("#plugin-package-status").text_content())
                self.assertFalse(page.locator("#capabilities-dialog").evaluate("node=>node.open"))
                self.assertFalse(page.locator("#setup-dialog").evaluate("node=>node.open"))
        # The protection still permits the requested handoff after the user
        # deliberately discards the unsaved form.
        page.locator("#plugin-draft-cancel").click()
        installed.get_by_role("button",name="Set up connection",exact=True).click()
        page.wait_for_function("!document.querySelector('#plugin-packages-dialog').open&&document.querySelector('#capabilities-dialog').open")
        self.assertEqual(page.locator("#extension-name").input_value(),"Research sources")
