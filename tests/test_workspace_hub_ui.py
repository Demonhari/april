"""Real composed UI checks: deliberate navigation, privacy and inert previews."""
from test_ui_workspace import BrowserHarness


HUB_MOCK = r'''
Object.assign(uiState.capabilities, {account_scope:"owner-a", inbox:{unread:2,preferences:{desktop:false,include_chat:false},items:[
 {id:"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",source:"research",status:"awaiting_review",created:100,is_read:false,chat_id:"chat1",title:"Reviewed research"},
 {id:"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",source:"schedule",status:"failed",created:99,is_read:false,chat_id:"chat1",title:"Scheduled check"}]},
 capability_directory:{network_checked:false,note:"Local readiness only",extension_note:"Review extension tools separately",items:[
 {id:"research",label:"Web research and weather",group:"Research",state:"ready",detail:"Source-backed weather snapshots",permission:"Select Web per turn",action:"research"},
 {id:"provider:github",label:"GitHub",group:"Connected apps",state:"needs_setup",detail:"Separate provider connection",permission:"Choose account scopes",action:"providers",provider:"github"}]}});
uiState.library.push({id:"file2",name:"z_data.csv",size:900,added:5,index_status:"Indexed"});
window.hubMethods = new Set(["list_notifications","configure_notifications","mark_notifications","clear_read_notifications","preview_library_file"]);
const hubBase=window.pywebview.api;
window.pywebview.api=new Proxy(hubBase,{get:(target,name)=>!hubMethods.has(name)?target[name]:async(...args)=>{
 uiCalls.push({name,args});
 if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];if(result)return result;}
 const inbox=uiState.capabilities.inbox;
 if(name==="list_notifications")return {value:{...structuredClone(inbox),items:inbox.items.filter(row=>args[0]||!row.is_read)}};
 if(name==="configure_notifications"){inbox.preferences=structuredClone(args[0]);return {value:args[0]};}
 if(name==="mark_notifications"){for(const row of inbox.items)if(args[0].includes(row.id))row.is_read=args[1]!==false;inbox.unread=inbox.items.filter(row=>!row.is_read).length;return {value:true};}
 if(name==="clear_read_notifications"){inbox.items=inbox.items.filter(row=>!row.is_read);return {value:{removed:1}};}
 if(name==="preview_library_file")return {value:{id:args[0],name:"report.pdf",size:2000,text:"<script>window.previewRan=true</script>\nStored excerpt",shown_characters:70,stored_characters:70,truncated:false,index_status:"Indexed text",note:"Local stored excerpt only"}};
 return {value:true};
}});
'''


class WorkspaceHubUITests(BrowserHarness):
    EXTRA_MOCK = HUB_MOCK

    def test_directory_filters_and_navigation_never_grant_access(self):
        page = self.page
        # Local preference discovery has no provider or device access.
        self.assertLessEqual(set(page.evaluate("uiCalls.map(call=>call.name)")), {"state", "refresh_models", "get_intelligence_preferences"})
        page.locator("#directory-open").click()
        page.locator("#directory-query").fill("weather")
        self.assertEqual(page.locator("#directory-list .hub-card").count(), 1)
        self.assertIn("Web research", page.locator("#directory-list").inner_text())
        page.locator("#directory-query").fill("")
        page.locator("#directory-status").select_option("needs_setup")
        self.assertIn("GitHub", page.locator("#directory-list").inner_text())
        page.locator("#directory-list button").click()
        self.assertTrue(page.locator("#setup-dialog").evaluate("node=>node.open"))
        self.assertEqual(page.locator("#setup-provider").input_value(), "github")
        calls = page.evaluate("uiCalls.map(call=>call.name)")
        self.assertFalse(set(calls) & {"send", "connect_app", "connect_oauth_app", "check_connections", "enable_execution"})

    def test_completion_preferences_and_marking_are_deliberate(self):
        page = self.page
        self.assertEqual(page.locator("#inbox-open").inner_text(), "Inbox (2)")
        page.locator("#inbox-open").click()
        self.assertIn("Needs attention", page.locator("#inbox-list").inner_text())
        page.locator("#inbox-dialog summary").click()
        page.locator("#inbox-desktop").check()
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='configure_notifications')"))
        page.locator("#inbox-save").click()
        page.wait_for_function("uiCalls.some(call=>call.name==='configure_notifications') && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='configure_notifications').args[0]"), {"desktop": True, "include_chat": False})
        page.locator("#inbox-mark-all").click()
        page.wait_for_function("uiState.capabilities.inbox.unread===0 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='mark_notifications').args[0].length"), 2)
        page.locator("#inbox-read").check()
        page.wait_for_function("document.querySelectorAll('#inbox-list .inbox-row').length===2")
        page.locator("#inbox-list").get_by_role("button", name="Open result").first.click()
        page.wait_for_function("!document.getElementById('inbox-dialog').open && current==='chat1'")
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='send')"))

    def test_library_filters_preview_remains_inert_and_unsent(self):
        page = self.page
        page.locator("#library").click()
        page.locator("#library-kind").select_option("data")
        self.assertIn("z_data.csv", page.locator("#library-list").inner_text())
        self.assertNotIn("report.pdf", page.locator("#library-list").inner_text())
        page.locator("#library-kind").select_option("documents")
        page.locator("#library-list").get_by_role("button", name="Preview", exact=True).click()
        page.wait_for_function("document.getElementById('library-preview-dialog').open")
        self.assertIn("<script>", page.locator("#library-preview-text").inner_text())
        self.assertFalse(page.evaluate("!!window.previewRan"))
        self.assertFalse(page.evaluate("uiCalls.some(call=>['send','attach_library'].includes(call.name))"))

    def test_inbox_actions_work_while_another_task_is_running(self):
        page=self.page
        page.evaluate("uiState.busy=true;refreshState()")
        page.wait_for_function("state.busy && !localBusy")
        page.locator("#inbox-open").click()
        page.locator("#inbox-mark-all").click()
        page.wait_for_function("uiState.capabilities.inbox.unread===0 && !localBusy")
        self.assertTrue(page.evaluate("uiCalls.some(call=>call.name==='mark_notifications')"))

    def test_late_preview_cannot_cross_account_change(self):
        page = self.page
        page.evaluate("uiHoldActions.push('preview_library_file')")
        page.locator("#library").click()
        page.locator("#library-list").get_by_role("button", name="Preview", exact=True).first.click()
        page.wait_for_function("!!uiPendingActions.preview_library_file")
        page.evaluate("uiState.email='different@example.invalid';uiState.capabilities.account_scope='owner-b';uiState.capabilities.inbox={unread:0,items:[],preferences:{}};refreshState()")
        page.wait_for_function("state.capabilities.account_scope==='owner-b'")
        page.evaluate("uiPendingActions.preview_library_file({value:{name:'old account',text:'old secret'}})")
        page.wait_for_function("!uiPendingActions.preview_library_file")
        self.assertFalse(page.locator("#library-preview-dialog").evaluate("node=>node.open"))
        self.assertNotIn("old secret", page.locator("#library-preview-text").inner_text())
