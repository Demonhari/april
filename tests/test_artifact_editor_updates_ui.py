"""Real UI/native draft transforms for pasted ranges and slide arrangement."""
from chat import ChatError
from space_editing import transform
from tests.test_space_ui import MOCK as SPACE_MOCK
from tests.test_ui_workspace import BrowserHarness


class ArtifactEditorBrowserTests(BrowserHarness):
    EXTRA_MOCK = SPACE_MOCK

    def setUp(self):
        super().setUp()

        def local_transform(args):
            try:
                return {"value": transform(*args)}
            except ChatError as exc:
                return {"error": str(exc)}

        self.page.expose_function("localEditorTransform", local_transform)
        self.page.evaluate("""()=>{
          const previous=window.pywebview.api;
          window.pywebview.api=new Proxy(previous,{get:(target,name)=>{
            if(name!=='space_transform')return target[name];
            return async(...args)=>{
              uiCalls.push({name,args:structuredClone(args)});
              if(uiHoldActions.includes(name)){
                const result=await new Promise(resolve=>uiPendingActions[name]=resolve);
                delete uiPendingActions[name];return result;
              }
              return localEditorTransform(args);
            };
          }});
        }""")

    def open_item(self, ident):
        self.page.locator("#space-open").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_sources')&&!localBusy")
        self.page.locator('[data-space-id="' + ident + '"]').click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='space_get')&&!localBusy")

    def test_bulk_range_edits_reach_real_validation_and_only_save_an_explicit_revision(self):
        page = self.page
        self.open_item("book1")
        page.get_by_text("Paste a rectangular cell range", exact=True).click()
        page.get_by_label("Paste starting cell", exact=True).fill("A2")
        page.get_by_label("Pasted cell types", exact=True).select_option("values")
        page.get_by_label("Tab-separated cells", exact=True).fill("001\t42\n=literal\tTRUE")
        page.get_by_role("button", name="Apply pasted range to draft", exact=True).click()
        page.wait_for_function("document.querySelector('#space-status').textContent.includes('Updated a 2 × 2 rectangle')&&!localBusy")
        self.assertEqual(page.get_by_label("Data!A2", exact=True).input_value(), "001")
        self.assertEqual(page.get_by_label("Data!B2", exact=True).input_value(), "42")
        self.assertEqual(page.get_by_label("Data!A3", exact=True).input_value(), "=literal")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save'||c.name==='space_export'||c.name==='send')"))
        page.locator("#space-save").click()
        page.wait_for_function("uiSpace.book1.revision===2&&!localBusy")
        self.assertEqual(page.evaluate("uiSpace.book1.content.sheets[0].rows.slice(1).map(row=>row.slice(0,2))"), [["001", 42], ["=literal", True]])
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='space_save').args.slice(4,6)"), ["book1", 1])

    def test_invalid_paste_stays_visible_for_correction_and_does_not_overwrite_saved_values(self):
        page = self.page
        self.open_item("book1")
        original = page.get_by_label("Data!A2", exact=True).input_value()
        page.get_by_text("Paste a rectangular cell range", exact=True).click()
        page.get_by_label("Paste starting cell", exact=True).fill("A20")
        page.get_by_label("Tab-separated cells", exact=True).fill("outside")
        page.get_by_role("button", name="Apply pasted range to draft", exact=True).click()
        page.wait_for_function("document.querySelector('#space-status').textContent.includes('must fit inside')&&!localBusy")
        self.assertEqual(page.get_by_label("Tab-separated cells", exact=True).input_value(), "outside")
        self.assertEqual(page.get_by_label("Data!A2", exact=True).input_value(), original)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))

    def test_relative_formula_fill_reaches_real_transform_and_requires_explicit_save(self):
        page = self.page
        page.evaluate("uiSpace.book1.content={format:'xlsx',title:'Budget',sheets:[{name:'Data',rows:[[5,1,{formula:'=$A$1+B1'}],[6,2,null],[7,3,null]]}]}")
        self.open_item("book1")
        page.get_by_text("Copy and fill formulas", exact=True).click()
        page.get_by_label("Source cell range", exact=True).fill("C1")
        page.get_by_label("Destination cell range", exact=True).fill("C2:C3")
        page.get_by_role("button", name="Copy range to draft", exact=True).click()
        page.wait_for_function("document.querySelector('#space-status').textContent.includes('2 formulas copied')&&!localBusy")
        self.assertEqual(page.get_by_label("Data!C3", exact=True).input_value(), "=$A$1+B3")
        self.assertIsNone(page.evaluate("uiSpace.book1.content.sheets[0].rows[2][2]"))
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save'||c.name==='send')"))
        page.locator("#space-save").click()
        page.wait_for_function("uiSpace.book1.revision===2&&!localBusy")
        self.assertEqual(page.evaluate("uiSpace.book1.content.sheets[0].rows[2][2]"), {"formula": "=$A$1+B3"})

    def test_slide_selection_aligns_actual_components_and_keeps_save_separate(self):
        page = self.page
        page.evaluate("""uiSpace.deck={id:'deck',chat_id:'chat1',project:'Work',kind:'presentation',title:'Review',revision:1,references:[],
          content:{format:'pptx',title:'Review',slides:[{layout:'custom',title:'Review',elements:[
            {type:'text',x:1,y:1,width:2,height:1,text:'First'},
            {type:'text',x:5,y:3,width:2,height:1,text:'Second'},
            {type:'shape',shape:'rectangle',x:9,y:5,width:2,height:1,fill:'287D86'}]}]}}""")
        self.open_item("deck")
        apply = page.get_by_role("button", name="Arrange selected components", exact=True)
        self.assertTrue(apply.is_disabled())
        page.get_by_label("Select slide component 1", exact=True).check()
        page.get_by_label("Select slide component 2", exact=True).check()
        page.get_by_role("combobox", name="Arrange selected components", exact=True).select_option("top")
        apply.click()
        page.wait_for_function("document.querySelector('#space-status').textContent.includes('Arranged 2 selected components')&&!localBusy")
        self.assertEqual(page.get_by_label("y 2", exact=True).input_value(), "1")
        self.assertEqual(page.get_by_label("y 3", exact=True).input_value(), "5")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))
        self.assertEqual(page.evaluate("uiSpace.deck.content.slides[0].elements[1].y"), 3)
        page.locator("#space-save").click()
        page.wait_for_function("uiSpace.deck.revision===2&&!localBusy")
        self.assertEqual(page.evaluate("uiSpace.deck.content.slides[0].elements.map(e=>e.y)"), [1, 1, 5])
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send'||c.name==='space_export')"))

    def test_late_paste_cannot_cross_an_account_change(self):
        page = self.page
        self.open_item("book1")
        page.evaluate("uiHoldActions=['space_transform']")
        page.get_by_text("Paste a rectangular cell range", exact=True).click()
        page.get_by_label("Tab-separated cells", exact=True).fill("private draft")
        page.get_by_role("button", name="Apply pasted range to draft", exact=True).click()
        page.wait_for_function("!!uiPendingActions.space_transform")
        page.evaluate("uiState.capabilities.account_scope='space-owner-b';refreshState()")
        page.wait_for_function("!document.querySelector('#space-dialog').open")
        page.evaluate("""()=>{uiHoldActions=[];uiPendingActions.space_transform({value:{content:{format:'xlsx',title:'Old account',sheets:[{name:'Data',rows:[['private draft']]}]},receipt:{note:'Old account'},saved:false}});} """)
        page.wait_for_function("!uiPendingActions.space_transform&&!localBusy")
        self.assertEqual(page.locator("#space-content").text_content(), "")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='space_save')"))
