"""Composed profile workflow preserves actual source selection and one-use review."""
from test_ui_workspace import BrowserHarness


PROFILE_MOCK = r'''
uiState.capabilities.account_scope="profile-owner";
window.profileData={profiles:[],drafts:[{id:"draft1",chat_id:"profile-chat",model:"model1",scope_project:"",created:1,state:"ready",note:"Ready for exact citation review"}],sources:[
 {id:"memory1",revision:3,memory_key:"Device",content:"Uses a MacBook",scope_project:""},
 {id:"memory2",revision:5,memory_key:"Style",content:"Prefers concise replies",scope_project:""}],note:"Select approved source records"};
const profileBase=window.pywebview.api;
window.pywebview.api=new Proxy(profileBase,{get:(target,name)=>{
 if(!["memory_profile_state","start_memory_profile","prepare_memory_profile","approve_memory_profile","schedule_memory_profile","disable_memory_profile","discard_memory_profile_draft"].includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const value=await new Promise(resolve=>uiPendingActions[name]=resolve);delete uiPendingActions[name];return value;}
  if(name==="memory_profile_state")return {value:structuredClone(profileData)};
  if(name==="prepare_memory_profile")return {value:{review_id:"review1",profile:{version:1,statements:[{section:"context",text:"<img src=x onerror=alert(1)> Uses a MacBook",sources:[{id:"memory1",quote:"Uses a MacBook"}]}]},sources:profileData.sources,note:"Review each sentence and exact quote",omitted_sources:1}};
  if(name==="approve_memory_profile"){profileData.profiles=[{scope_project:"",revision:1,enabled:true,current:true,profile:{version:1,statements:[{section:"context",text:"Uses a MacBook"}]}}];return {value:{approved:true}};}
  if(name==="start_memory_profile")return {value:{id:"draft2",chat_id:"profile-chat",source_count:2}};
  if(name==="schedule_memory_profile")return {value:{schedule_id:"profile-schedule",note:"New drafts require separate approval."}};
  return {value:true};
 };
}});
'''


class MemoryProfileUITests(BrowserHarness):
    EXTRA_MOCK = PROFILE_MOCK

    def open_profiles(self):
        self.page.locator("#memory-open").click()
        self.page.wait_for_function("!localBusy")
        self.page.locator("#memory-profile-open").click()
        self.page.wait_for_function("document.querySelectorAll('#memory-profile-sources input').length===2 && !localBusy")

    def test_selects_exact_source_revisions_and_requires_separate_safe_review(self):
        self.open_profiles()
        self.assertTrue(self.page.locator("#memory-profile-start").is_disabled())
        for node in self.page.locator("#memory-profile-sources input").all(): node.check()
        self.page.locator("#memory-profile-start").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='start_memory_profile') && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.find(c=>c.name==='start_memory_profile').args"),
                         [[{"id": "memory1", "revision": 3}, {"id": "memory2", "revision": 5}], "model1"])
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_memory_profile')"))
        self.page.get_by_role("button", name="Review profile", exact=True).click()
        self.page.wait_for_function("document.getElementById('memory-profile-review-dialog').open")
        self.assertIn("revision 3", self.page.locator("#memory-profile-review-statements").text_content())
        self.assertEqual(self.page.locator("#memory-profile-review-statements img").count(), 0)
        self.page.locator("#memory-profile-approve").click()
        self.page.wait_for_function("!document.getElementById('memory-profile-review-dialog').open && !localBusy")
        self.assertEqual(self.page.evaluate("uiCalls.filter(c=>c.name==='approve_memory_profile').map(c=>c.args)"), [["review1"]])
        self.assertIn("current and approved", self.page.locator("#memory-profile-approved").text_content())
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>['send','prepare_external_action'].includes(c.name))"))

    def test_late_profile_review_cannot_cross_account_or_private_mode(self):
        self.open_profiles()
        self.page.evaluate("uiHoldActions=['prepare_memory_profile']")
        self.page.get_by_role("button", name="Review profile", exact=True).click()
        self.page.wait_for_function("!!uiPendingActions.prepare_memory_profile")
        self.page.evaluate("uiState.capabilities.account_scope='new-account';refreshState()")
        self.page.wait_for_function("state.capabilities.account_scope==='new-account'")
        self.page.evaluate("uiPendingActions.prepare_memory_profile({value:{review_id:'old-review',profile:{statements:[{text:'Prior private summary'}]},sources:[],note:'Prior private text'}})")
        self.page.wait_for_function("!localBusy")
        self.assertFalse(self.page.locator("#memory-profile-review-dialog").evaluate("node=>node.open"))
        self.assertEqual(self.page.locator("#memory-profile-review-statements").text_content(), "")

    def test_refresh_schedule_uses_selected_ids_and_explicit_time_without_approval(self):
        self.open_profiles()
        for node in self.page.locator("#memory-profile-sources input").all(): node.check()
        self.page.get_by_text("Recurring draft refresh", exact=True).click()
        self.page.locator("#memory-profile-when").fill("2026-12-15T09:00")
        self.page.locator("#memory-profile-interval").fill("48")
        self.page.locator("#memory-profile-schedule").click()
        self.page.wait_for_function("uiCalls.some(c=>c.name==='schedule_memory_profile') && !localBusy")
        args = self.page.evaluate("uiCalls.find(c=>c.name==='schedule_memory_profile').args")
        self.assertEqual(args[:2], [[{"id": "memory1", "revision": 3}, {"id": "memory2", "revision": 5}], "model1"])
        self.assertEqual(args[3], 172800)
        self.assertFalse(self.page.evaluate("uiCalls.some(c=>c.name==='approve_memory_profile')"))
