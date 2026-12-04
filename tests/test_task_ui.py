"""Task selection and explicit continuation limits in the composed offline UI."""
from tests.test_ui_workspace import BrowserHarness


class TaskBrowserTests(BrowserHarness):
    def test_keep_working_limits_are_submitted_only_for_work_modes(self):
        page=self.page
        page.locator("#experience").select_option("research")
        page.locator("#turn-options").click()
        page.locator("#task-max-segments").select_option("8")
        page.locator("#task-max-minutes").select_option("45")
        page.locator('[data-close="turn-options-dialog"]').click()
        page.locator("#input").fill("Research this within my selected limits")
        page.locator("#send").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='send') && !localBusy")
        options=page.evaluate("uiCalls.find(c=>c.name==='send').args[3]")
        self.assertTrue(options["auto_continue"])
        self.assertEqual((options["max_segments"],options["max_minutes"]),(8,45))
        page.locator("#experience").select_option("chat")
        self.assertFalse(page.evaluate("genOptions().auto_continue"))

    def test_task_list_stops_exact_chat_and_new_chat_remains_available(self):
        page=self.page
        page.evaluate("uiState.busy=true;uiState.global_busy=true;uiState.running_tasks=[{id:'task-1',chat_id:'chat1',activity:'Reading selected sources',elapsed_seconds:4,resources:[],stopping:false}];refreshState()")
        page.wait_for_function("state.busy && state.running_tasks.length===1")
        self.assertFalse(page.locator("#new").is_disabled())
        page.locator("#running-tasks-open").click()
        self.assertIn("Reading selected sources",page.locator("#running-tasks-dialog").inner_text())
        page.locator("#running-tasks-dialog").get_by_role("button",name="Stop",exact=True).click()
        page.wait_for_function("uiCalls.some(c=>c.name==='stop')")
        self.assertEqual(page.evaluate("uiCalls.find(c=>c.name==='stop').args"),["chat1"])
