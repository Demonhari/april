"""Offline browser checks for fixed components and per-turn skill selection."""
import json
import unittest

from rich import render_block
from artifact_preview import template, templates
import test_ui_workspace as base_ui

ROOT = base_ui.ROOT


class ExtensionBrowserTests(base_ui.BrowserHarness):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.page.evaluate("typeof window.aprilSelectedSkills === 'function'"))

    def test_table_quiz_and_form_are_interactive_without_sending(self):
        table = render_block("april-table", json.dumps({"title":"Inventory","headers":["Item","Units"],"rows":[["Beta",20],["Alpha",3]]}))
        quiz = render_block("april-quiz",json.dumps({"title":"Practice","questions":[{"question":"2 + 2?","options":["3","4"],"answer":1,"explanation":"Two pairs make four."}]}))
        form = render_block("april-form",json.dumps({"title":"Project","fields":[{"id":"topic","label":"Topic","type":"text","required":True}]}))
        self.page.evaluate("html => {uiState.messages=[{id:12,role:'assistant',body:'Data components',html,status:'complete',attachments:[]}]; return refreshState();}", table+quiz+form)
        self.page.locator(".table-sort").nth(1).click()
        self.assertEqual(self.page.locator(".interactive-table tbody tr").first.text_content(),"Alpha3")
        self.page.locator(".table-filter").fill("beta")
        self.assertEqual(self.page.locator(".interactive-table tbody tr:visible").count(),1)
        self.page.locator(".interactive-quiz input").nth(1).check()
        self.page.locator(".quiz-check").click()
        self.assertEqual(self.page.locator(".quiz-score").text_content(),"1 of 1 correct")
        self.page.locator(".interactive-form input").fill("Shipping plan")
        self.page.locator(".form-use").click()
        self.assertIn("Topic: Shipping plan",self.page.locator("#input").input_value())
        self.assertEqual(self.page.evaluate("uiCalls.filter(call => call.name==='send').length"),0)
        self.page.evaluate("() => {uiState.activity='Progress updated'; return refreshState();}")
        self.assertEqual(self.page.locator(".interactive-form input").input_value(),"Shipping plan")
        self.assertTrue(self.page.locator(".interactive-quiz input").nth(1).is_checked())

    def test_skills_apply_only_to_selected_turn_and_clear_on_account_change(self):
        self.page.evaluate("() => {uiState.capabilities.skills=[{id:'skill1',title:'Careful review',description:'Check evidence',revision:1}]; return refreshState();}")
        self.page.locator("#turn-options").click()
        self.page.locator("#turn-skill-list input").check()
        self.assertEqual(self.page.evaluate("genOptions().skills"),["skill1"])
        self.page.locator("#turn-options-dialog button[data-close]").first.click()
        self.page.locator("#input").fill("Review this plan")
        self.page.locator("#send").click()
        self.page.wait_for_function("uiCalls.some(call=>call.name==='send') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(call=>call.name==='send').args[3].skills"),["skill1"])
        self.assertEqual(self.page.evaluate("genOptions().skills"),[])
        self.page.locator("#turn-options").click(); self.page.locator("#turn-skill-list input").check()
        self.page.evaluate("() => {uiState.email='other@example.invalid';uiState.capabilities.skills=[];return refreshState();}")
        self.assertEqual(self.page.evaluate("window.aprilSelectedSkills()"),[])

    def test_tool_selection_is_saved_from_checkbox_names(self):
        self.page.evaluate("""() => {
          const base=window.pywebview.api;
          window.catalog={id:'ext1',name:'Notes',url:'https://example.test/mcp',tools:[{name:'read_note',description:'Read notes',inputSchema:{type:'object'},enabled:true},{name:'write_note',description:'Write notes',inputSchema:{type:'object'},enabled:true}]};
          window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
            if(name==='extension_tools')return {value:structuredClone(catalog)};
            if(name==='set_extension_tools'){window.savedToolNames=args[1];catalog.tools.forEach(t=>t.enabled=args[1].includes(t.name));return {value:structuredClone(catalog)};}
            return base[name](...args);
          }});
          uiState.capabilities.extensions=[{id:'ext1',name:'Notes',url:'https://example.test/mcp',tools:2,discovered_tools:2}];return refreshState();
        }""")
        self.page.locator("#capabilities").click()
        self.page.locator("#extension-manage-choice").select_option("ext1")
        self.page.locator("#extension-manage-open").click()
        self.page.locator("#extension-tools-list input[data-tool='write_note']").uncheck()
        self.page.locator("#extension-tools-save").click()
        self.page.wait_for_function("window.savedToolNames !== undefined")
        self.assertEqual(self.page.evaluate("window.savedToolNames"),["read_note"])

    def open_template_editor(self):
        self.page.evaluate("""data => {
          const base=window.pywebview.api;
          window.templatePreviews=[];window.templateExports=[];
          window.pywebview.api=new Proxy({}, {get:(_,name)=>async(...args)=>{
            if(name==='get_artifact_template') {
              if(window.holdTemplate)await new Promise(resolve=>window.releaseTemplate=resolve);
              return {value:structuredClone(data.specs[args[0]])};
            }
            if(name==='preview_artifact') {
              templatePreviews.push(structuredClone(args[0]));
              return {value:{html:'<p>Content preview</p>'}};
            }
            if(name==='export_file') {templateExports.push(structuredClone(args[0]));return {value:true};}
            return base[name](...args);
          }});
          uiState.capabilities.artifact_templates=data.catalog;return refreshState();
        }""", {"catalog":templates(),"specs":{item["id"]:template(item["id"]) for item in templates()}})
        self.page.locator("#capabilities").click()
        self.page.locator("#artifact-templates-open").click()

    def choose_template(self, ident, kind):
        self.page.locator("#artifact-template-choice").select_option(ident)
        self.page.wait_for_function("kind=>!localBusy && templatePreviews.at(-1)?.format===kind",arg=kind)

    def test_template_fields_edit_document_workbook_and_slides(self):
        self.open_template_editor()
        self.choose_template("meeting-notes","docx")
        self.assertEqual(self.page.locator("#artifact-template-data").count(),0)
        self.page.locator("#artifact-template-title").fill("Team decisions")
        self.page.locator("[data-template-field='block-1-text']").fill("Date: Friday\nPurpose: Plan launch")
        self.page.locator("[data-template-field='block-3-bullets']").fill("Ship the preview\nReview feedback")
        self.page.locator("[data-template-cell='0-0']").fill("Prepare launch")
        self.page.locator("#artifact-template-preview").click()
        self.page.wait_for_function("!localBusy && templatePreviews.at(-1)?.title==='Team decisions'")
        document=self.page.evaluate("templatePreviews.at(-1)")
        self.assertEqual(document["blocks"][1]["text"],"Date: Friday\nPurpose: Plan launch")
        self.assertEqual(document["blocks"][3]["items"],["Ship the preview","Review feedback"])
        self.assertEqual(document["blocks"][5]["rows"][0][0],"Prepare launch")
        self.page.locator("#artifact-template-save").click()
        self.page.wait_for_function("!localBusy && templateExports.length===1")
        self.assertEqual(self.page.evaluate("templateExports[0]"),document)

        self.choose_template("budget","xlsx")
        self.page.locator("[data-template-cell='1-0']").fill("Engineering")
        self.page.locator("[data-template-cell='1-1']").fill("1200.5")
        self.page.locator("[data-template-cell='1-2']").fill("800")
        self.assertEqual(self.page.locator(".template-formula").count(),6)
        self.assertEqual(self.page.locator("input[data-template-cell='1-3']").count(),0)
        self.page.locator("#artifact-template-save").click()
        self.page.wait_for_function("!localBusy && templateExports.length===2")
        workbook=self.page.evaluate("templateExports[1]")
        self.assertEqual(workbook["rows"][1][0],"Engineering")
        self.assertEqual(workbook["rows"][1][1],{"value":1200.5,"number_format":"#,##0.00"})
        self.assertEqual(workbook["rows"][1][2]["value"],800)
        self.assertEqual(workbook["rows"][1][3],{"formula":"=B2-C2"})

        self.choose_template("review-deck","pptx")
        self.page.locator("[data-template-field='slide-0-title']").fill("Launch review")
        self.page.locator("[data-template-field='slide-0-subtitle']").fill("Friday · Product team")
        self.page.locator("[data-template-field='slide-0-notes']").fill("Open with the outcome.")
        self.page.locator(".template-part > summary").nth(1).click()
        self.page.locator("[data-template-field='slide-1-left']").fill("Preview shipped\nFeedback reviewed")
        self.page.locator("[data-template-field='slide-1-right']").fill("Customer interviews")
        self.page.locator(".template-part > summary").nth(2).click()
        self.page.locator("[data-template-cell='0-0']").fill("Approve rollout")
        self.page.locator("#artifact-template-preview").click()
        self.page.wait_for_function("!localBusy && templatePreviews.at(-1)?.slides?.[0]?.title==='Launch review'")
        deck=self.page.evaluate("templatePreviews.at(-1)")
        self.assertEqual(deck["slides"][0]["subtitle"],"Friday · Product team")
        self.assertEqual(deck["slides"][0]["notes"],"Open with the outcome.")
        self.assertEqual(deck["slides"][1]["left"],["Preview shipped","Feedback reviewed"])
        self.assertEqual(deck["slides"][1]["right"],["Customer interviews"])
        self.assertEqual(deck["slides"][2]["rows"][0][0],"Approve rollout")
        self.page.locator("#artifact-template-save").click()
        self.page.wait_for_function("!localBusy && templateExports.length===3")
        self.assertEqual(self.page.evaluate("templateExports[2]"),deck)

    def test_template_editor_discards_pending_result_after_account_change(self):
        self.open_template_editor()
        self.choose_template("meeting-notes","docx")
        self.page.locator("#artifact-template-title").fill("Private notes")
        self.page.evaluate("window.holdTemplate=true")
        self.page.locator("#artifact-template-choice").select_option("budget")
        self.page.wait_for_function("typeof window.releaseTemplate==='function'")
        self.page.evaluate("() => {uiState.capabilities.account_scope='different-account';return refreshState();}")
        self.page.evaluate("window.releaseTemplate()")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#artifact-template-title").input_value(),"")
        self.assertEqual(self.page.locator("#artifact-template-fields input, #artifact-template-fields textarea").count(),0)
        self.assertEqual(self.page.locator("#artifact-template-output").text_content(),"")
        self.assertTrue(self.page.locator("#artifact-template-save").is_disabled())
        self.assertEqual(self.page.evaluate("templateExports.length"),0)


if __name__ == "__main__":
    unittest.main()
