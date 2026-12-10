"""Hosted-work consent and delayed-result account isolation in the composed UI."""
from test_ui_workspace import BrowserHarness
from test_production_ui import UPGRADE_MOCK


REMOTE_MOCK=UPGRADE_MOCK+r'''
uiState.capabilities.remote_worker={connected:false,owner_namespace:"a".repeat(64)};
const remoteBase=window.pywebview.api;
window.pywebview.api=new Proxy(remoteBase,{get:(target,name)=>{
 if(!["connect_remote_worker","remote_worker_jobs","remote_worker_schedules","submit_remote_job","import_remote_result","configure_remote_result_import","check_remote_results_now","remote_worker_health","remote_email_receipts"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="connect_remote_worker"){uiState.capabilities.remote_worker={connected:true,endpoint:args[0],owner_namespace:"a".repeat(64),info:{models:["authorized-model"],providers:["github"],allow_web:true,health_supported:true,email_supported:true}};return {value:true};}
  if(name==="submit_remote_job")return {value:{id:"b".repeat(32),state:"queued"}};
  if(name==="remote_worker_jobs")return {value:{jobs:[{id:"b".repeat(32),title:"Completed research",state:"completed"}]}};
  if(name==="remote_worker_schedules")return {value:{schedules:[]}};
  if(name==="remote_worker_health")return {value:{read_only:true,jobs:{queued:1},credentials:{chatgpt:{state:"expired",expires_at:1000},providers:{github:{state:"unknown"}},recovery:"Renew authorization on the server."}}};
  if(name==="remote_email_receipts")return {value:{read_only:true,routes:[{id:"research",recipient:"april@example.test",senders:["owner@example.test"],title:"Summarize mail",providers:[],web:false,enabled:true,subscription_pending:false}],receipts:[{id:"c".repeat(64),sender:"owner@example.test",subject:"<img src=x onerror=alert(1)>",state:"completed",received:1000,attachment_count:1,attachment_omitted:1}]}};
  if(name==="import_remote_result")return {value:{chat_id:"remote-chat",imported:true}};
  if(name==="configure_remote_result_import"){uiState.capabilities.remote_worker.auto_import={enabled:args[0],interval_seconds:args[1],last_checked:0,imported_count:0};return {value:uiState.capabilities.remote_worker.auto_import};}
  if(name==="check_remote_results_now"){uiState.capabilities.remote_worker.auto_import={...uiState.capabilities.remote_worker.auto_import,last_checked:100,imported_count:1};return {value:true};}
  return {value:true};
 };
}});
'''


class RemoteWorkBrowserTests(BrowserHarness):
    EXTRA_MOCK=REMOTE_MOCK

    def connect(self):
        self.page.locator("#remote-work-open").click()
        self.page.locator("#remote-work-endpoint").fill("https://worker.example.test")
        self.page.locator("#remote-work-connect").click()
        self.page.wait_for_function("state.capabilities.remote_worker.connected && !localBusy")

    def test_connection_has_no_webview_token_or_automatic_submission(self):
        self.connect()
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='connect_remote_worker').args"),["https://worker.example.test"])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='submit_remote_job')"))
        self.assertFalse(self.page.locator("#remote-work-web").is_checked())
        self.assertFalse(self.page.locator("#remote-work-providers input").is_checked())

    def test_health_and_email_are_explicit_reads_with_inert_source_text(self):
        self.connect()
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='remote_worker_health'||c.name==='remote_email_receipts')"))
        self.page.locator("#remote-service-refresh").click()
        self.page.wait_for_function("document.getElementById('remote-email-receipts').textContent.includes('completed') && !localBusy")
        self.assertIn("expired",self.page.locator("#remote-service-health").text_content())
        self.assertIn("april@example.test",self.page.locator("#remote-email-routes").text_content())
        self.assertIn("<img src=x",self.page.locator("#remote-email-receipts").text_content())
        self.assertEqual(self.page.locator("#remote-email-receipts img").count(),0)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='submit_remote_job')"))

    def test_inbox_does_not_reappear_after_account_switch(self):
        self.connect()
        self.page.evaluate("uiHoldActions=['remote_email_receipts']")
        self.page.locator("#remote-service-refresh").click()
        self.page.wait_for_function("!!uiPendingActions.remote_email_receipts")
        self.page.evaluate("uiState.capabilities.account_scope='new-account';uiState.capabilities.remote_worker={connected:false,owner_namespace:'e'.repeat(64)};refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='new-account'")
        self.page.evaluate("uiPendingActions.remote_email_receipts({value:{read_only:true,routes:[],receipts:[{subject:'Private earlier email',state:'completed',received:1000}]}})")
        self.page.wait_for_function("!localBusy")
        self.assertNotIn("Private earlier email",self.page.locator("#remote-email-receipts").text_content())
        self.assertEqual(self.page.locator("#remote-service-health").text_content(),"")

    def test_result_collection_requires_explicit_opt_in_and_does_not_submit_jobs(self):
        self.connect()
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='configure_remote_result_import')"))
        self.assertTrue(self.page.locator("#remote-import-check").is_disabled())
        self.page.locator("#remote-import-interval").fill("2")
        self.page.locator("#remote-import-enable").click()
        self.page.wait_for_function("state.capabilities.remote_worker.auto_import?.enabled && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='configure_remote_result_import').args"), [True,120])
        self.page.locator("#remote-import-check").click()
        self.page.wait_for_function("state.capabilities.remote_worker.auto_import.imported_count===1 && !localBusy")
        self.assertEqual(self.page.evaluate("current"), "chat1")
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='submit_remote_job')"))
        self.page.locator("#remote-import-disable").click()
        self.page.wait_for_function("!state.capabilities.remote_worker.auto_import.enabled && !localBusy")

    def test_explicit_task_scopes_and_result_import(self):
        self.connect()
        self.page.locator("#remote-work-title").fill("Read the repository")
        self.page.locator("#remote-work-prompt").fill("Review the selected repository's current CI evidence.")
        self.page.locator("#remote-work-providers input").check()
        self.page.locator("#remote-work-submit").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='submit_remote_job') && !localBusy && document.getElementById('remote-work-jobs').textContent.includes('Completed research')")
        spec=self.page.evaluate("uiCalls.find(c=>c.name==='submit_remote_job').args[0]")
        self.assertEqual(spec["providers"],["github"]);self.assertFalse(spec["web"])
        self.assertEqual(spec["model"],"authorized-model")
        self.page.get_by_role("button",name="Import result into chat",exact=True).click()
        self.page.wait_for_function("current==='remote-chat' && !localBusy")

    def test_delayed_remote_results_do_not_reappear_after_an_account_change(self):
        self.connect()
        self.page.evaluate("uiHoldActions=['remote_worker_jobs']")
        self.page.locator("#remote-work-refresh").click()
        self.page.wait_for_function("!!uiPendingActions.remote_worker_jobs")
        self.page.evaluate("uiState.capabilities.account_scope='account-b';uiState.capabilities.remote_worker={connected:false,owner_namespace:'c'.repeat(64)};refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='account-b'")
        self.page.evaluate("uiPendingActions.remote_worker_jobs({value:{jobs:[{id:'d'.repeat(32),title:'Private previous result',state:'completed'}]}})")
        self.page.wait_for_function("!localBusy")
        self.assertNotIn("Private previous result",self.page.locator("#remote-work-jobs").text_content())
        self.assertEqual(self.page.locator("#remote-work-prompt").input_value(),"")
