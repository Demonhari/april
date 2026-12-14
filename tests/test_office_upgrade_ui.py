"""The article editor previews local drafts and transfers only accepted source."""
from tests.test_ui_workspace import BrowserHarness


class LatexEditor(BrowserHarness):
    def test_source_stays_local_and_updates_only_on_acceptance(self):
        page=self.page
        page.evaluate("""() => {
          const prior=window.pywebview.api;
          window.pywebview.api=new Proxy(prior,{get:(target,name)=>name==='latex_preview'?async(source,page)=>{
            return {value:{page,count:2,image:"data:image/png;base64,iVBORw0KGgo="}};
          }:target[name]});
          document.getElementById('documents-dialog').showModal();
        }""")
        page.locator("#latex-open").click()
        page.locator("#latex-next").click()
        page.wait_for_function("document.getElementById('latex-page').textContent==='Page 2 of 2'")
        page.locator("#latex-source").fill("discard me")
        page.locator("#latex-close").click()
        self.assertEqual(page.locator("#document-body").input_value(),"")
        page.locator("#latex-open").click()
        page.locator("#latex-source").fill("new body")
        page.locator("#latex-use").click()
        self.assertEqual(page.locator("#document-body").input_value(),"new body")
        self.assertFalse(page.evaluate("uiCalls.some(c=>['send','save_document','latex_export'].includes(c.name))"))
