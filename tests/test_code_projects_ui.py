"""Composed repository controls keep native grants and turn selections distinct."""
from test_ui_workspace import BrowserHarness


MOCK = r'''
Object.assign(uiState.capabilities,{account_scope:"account-a",code_projects:{projects:[],maximum:3}});
const projectsBase=window.pywebview.api;
window.pywebview.api=new Proxy(projectsBase,{get:(target,name)=>!["add_code_project","remove_code_project","configure_repository_repair","code_projects_readiness"].includes(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return result;}
 if(name==="add_code_project"){uiState.capabilities.code_projects.projects.push({id:"a".repeat(32),label:args[0]||"API",folder:"/selected/api",enabled:true,running:false});return {value:uiState.capabilities.code_projects};}
 if(name==="configure_repository_repair"){uiState.capabilities.code_projects.projects[0].repair=args[1];return {value:true};}
 if(name==="remove_code_project"){uiState.capabilities.code_projects.projects=[];return {value:true};}
 return {value:{next_step:"The restricted runtime protocol is ready."}};
}});
'''


class CodeProjectsUITests(BrowserHarness):
    EXTRA_MOCK = MOCK

    def add_project(self):
        page = self.page
        page.locator("#code-projects-open").click()
        page.locator("#code-project-label").fill("API")
        page.locator("#code-project-add").click()
        page.wait_for_function("state.capabilities.code_projects.projects.length===1 && !localBusy")

    def test_native_selection_does_not_enable_the_next_turn_without_checkbox(self):
        self.add_project()
        self.assertEqual(self.page.evaluate("genOptions().code_projects"), [])
        self.assertEqual(self.page.evaluate("uiCalls.find(row=>row.name==='add_code_project').args"), ["API"])
        self.assertFalse(self.page.evaluate("uiCalls.some(row=>row.name==='send')"))

    def test_repair_opt_in_does_not_select_the_repository_or_start_work(self):
        self.add_project()
        toggle = self.page.get_by_label("Allow one repair and retest", exact=False)
        self.assertFalse(toggle.is_checked())
        toggle.check()
        self.page.wait_for_function("!localBusy && uiState.capabilities.code_projects.projects[0].repair")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='configure_repository_repair').args"), ["a"*32, True])
        self.assertEqual(self.page.evaluate("genOptions().code_projects"), [])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='send')"))

    def test_repository_turn_grant_resets_after_send(self):
        page = self.page
        self.add_project()
        page.locator("#code-projects-close").click()
        page.locator("#turn-options").click()
        page.locator('#code-project-choices input[type="checkbox"]').check()
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#input").fill("Implement the API change and run its check")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(row=>row.name==='send') && !localBusy")
        options = page.evaluate("uiCalls.find(row=>row.name==='send').args[3]")
        self.assertEqual(options["code_projects"], ["a" * 32])
        self.assertFalse(options["execute"])
        self.assertEqual(page.evaluate("genOptions().code_projects"), [])

    def test_late_runtime_readiness_cannot_render_under_another_account(self):
        page = self.page
        self.add_project()
        page.evaluate("uiHoldActions.push('code_projects_readiness')")
        page.locator("#code-project-list").get_by_role("button", name="Check runtime").click()
        page.wait_for_function("!!uiPendingActions.code_projects_readiness")
        page.evaluate("uiState.capabilities.account_scope='account-b';uiState.capabilities.code_projects.projects=[];refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='account-b'")
        page.evaluate("uiPendingActions.code_projects_readiness({value:{next_step:'PRIVATE_OLD_RESULT'}})")
        page.wait_for_function("!localBusy")
        self.assertNotIn("PRIVATE_OLD_RESULT", page.locator("#code-project-status").inner_text())
        self.assertEqual(page.evaluate("genOptions().code_projects"), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
