"""Email reply edits and previews cannot trigger sending without a fresh action."""
from test_remote_work_ui import REMOTE_MOCK
from test_ui_workspace import BrowserHarness


EMAIL_ACTION_MOCK = REMOTE_MOCK + r'''
uiState.connections.gmail=true;uiState.write_connections.gmail=true;
const replyBase=window.pywebview.api;
window.pywebview.api=new Proxy(replyBase,{get:(target,name)=>{
 if(!["prepare_remote_email_reply","prepare_remote_email_action","approve_external_action"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const value=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return value;}
  if(name==="prepare_remote_email_reply")return {value:{to:"owner@example.test",subject:"Re: Findings",body:"Read-only results <script>window.replyRan=true</script>",note:"Unsent draft",sent:false}};
  if(name==="prepare_remote_email_action")return {value:{id:"mail-review",chat_id:"mail-chat",preview:JSON.stringify({provider:args[1],action:"send_mail",arguments:{to:["owner@example.test"],subject:"Re: Findings",body:args[2]}}),note:"Exact action needs native confirmation",sent:false}};
  return {value:{accepted:true,id:"provider-receipt"}};
 };
}});
'''


class RemoteEmailActionUITests(BrowserHarness):
    EXTRA_MOCK = EMAIL_ACTION_MOCK

    def open_reply(self):
        self.page.locator("#remote-work-open").click()
        self.page.locator("#remote-work-endpoint").fill("https://worker.example.test")
        self.page.locator("#remote-work-connect").click()
        self.page.wait_for_function("state.capabilities.remote_worker.connected && !localBusy")
        self.page.locator("#remote-service-refresh").click()
        self.page.wait_for_function("document.getElementById('remote-email-receipts').textContent.includes('completed') && !localBusy")
        self.page.get_by_role("button", name="Prepare reply draft", exact=True).click()
        self.page.wait_for_function("document.querySelector('[aria-label=\"Edit unsent reply body\"]') && !localBusy")

    def test_edit_preview_then_separate_explicit_send_and_receipt(self):
        self.open_reply()
        self.assertFalse(self.page.evaluate("!!window.replyRan"))
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_external_action')"))
        self.page.get_by_label("Edit unsent reply body").fill("Owner-reviewed email wording")
        self.page.get_by_role("button", name="Review exact email action", exact=True).click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='prepare_remote_email_action') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='prepare_remote_email_action').args"),
                         ["c"*64, "gmail", "Owner-reviewed email wording"])
        self.assertIn("Owner-reviewed email wording", self.page.locator("#remote-email-receipts pre").text_content())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_external_action')"))
        self.page.get_by_role("button", name="Approve and send email", exact=True).click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='approve_external_action') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='approve_external_action').map(c=>c.args)"), [["mail-review"]])
        self.assertIn("does not verify delivery", self.page.locator("#remote-email-receipts").text_content())
        self.page.get_by_role("button", name="Open email action receipt", exact=True).click()
        self.page.wait_for_function("current==='mail-chat' && !localBusy")

    def test_edit_invalidates_old_preview_and_late_preview_does_not_cross_account(self):
        self.open_reply()
        self.page.get_by_role("button", name="Review exact email action", exact=True).click()
        self.page.wait_for_function("document.querySelector('#remote-email-receipts pre') && !localBusy")
        self.page.get_by_label("Edit unsent reply body").fill("A newer body")
        self.assertEqual(self.page.get_by_role("button", name="Approve and send email", exact=True).count(), 0)
        self.page.evaluate("uiHoldActions=['prepare_remote_email_action']")
        self.page.get_by_role("button", name="Review exact email action", exact=True).click()
        self.page.wait_for_function("!!uiPendingActions.prepare_remote_email_action")
        self.page.evaluate("uiState.capabilities.account_scope='new-account';uiState.capabilities.remote_worker={connected:false};refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='new-account'")
        self.page.evaluate("uiPendingActions.prepare_remote_email_action({value:{id:'old',preview:'Old private reply',note:'Old reply'}})")
        self.page.wait_for_function("!localBusy")
        self.assertEqual(self.page.locator("#remote-email-receipts").text_content(), "")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_external_action')"))
