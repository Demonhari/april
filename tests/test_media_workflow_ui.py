"""Offline composed-UI coverage for image reuse and reviewed profile transfer."""
import unittest
from tests.test_ui_workspace import BrowserHarness


MOCK=r'''
Object.assign(uiState.capabilities,{account_scope:"media-account-a",image_preferences:{size:"1024x1024",quality:"medium",background:"auto"},artifact_rendering:{pdf:true,office:false},generated_images:[{id:"image-one",prompt:"Generated image",created:1}]});
const previousMediaApi=window.pywebview.api;
window.pywebview.api=new Proxy(previousMediaApi,{get:(target,name)=>{
 const names=["save_image_preferences","attach_generated_image","review_account_profile","apply_account_profile","profile_import_conflicts"];
 if(!names.includes(name))return target[name];
 return async(...args)=>{
  uiCalls.push({name,args});
  if(uiHoldActions.includes(name)){const result=await new Promise(resolve=>{uiPendingActions[name]=resolve;});delete uiPendingActions[name];return result;}
  if(name==="save_image_preferences"){uiState.capabilities.image_preferences=structuredClone(args[0]);return {value:args[0]};}
  if(name==="attach_generated_image"){uiState.pending_files=[{name:"generated-image.png",size:2000}];return {value:uiState.pending_files};}
  if(name==="review_account_profile")return {value:{id:"profile-review-one",content:{preferences:{instructions:"<img src=x onerror=alert(1)>",memory:"Keep this note",theme:"dark"},memories:[{key:"units",content:"Use metric"}],skills:[]},note:"Review before merging."}};
  if(name==="apply_account_profile")return {value:{memories_added:1,skills_added:0,memories_pending:0,conflicts:0}};
  if(name==="profile_import_conflicts")return {value:[]};
  return {value:true};
 };
}});
'''


class MediaWorkflowBrowserTests(BrowserHarness):
    EXTRA_MOCK=MOCK

    def test_image_reuse_attaches_in_current_chat_without_sending(self):
        page=self.page
        page.locator(".image-reuse").click()
        page.wait_for_function("uiState.pending_files.length===1 && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='attach_generated_image').args"),["chat1","image-one"])
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='send')"))
        self.assertIn("generated-image.png",page.locator("#attachments").inner_text())

    def test_image_settings_preserve_selection_while_action_is_busy(self):
        page=self.page
        page.locator("#capabilities").click()
        page.locator("#media-size").select_option("1536x1024")
        page.locator("#media-quality").select_option("high")
        page.locator("#media-background").select_option("transparent")
        page.locator("#media-settings-save").click()
        page.wait_for_function("uiState.capabilities.image_preferences.quality==='high' && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='save_image_preferences').args[0]"),
            {"size":"1536x1024","quality":"high","background":"transparent"})

    def test_profile_content_is_escaped_and_requires_separate_apply(self):
        page=self.page
        page.locator("#project-sharing").click()
        page.locator("#profile-import").click()
        page.wait_for_function("document.getElementById('profile-review-dialog').open && !localBusy")
        self.assertEqual(page.locator("#profile-review-dialog img").count(),0)
        self.assertIn("<img",page.locator("#profile-review-dialog").inner_text())
        self.assertFalse(page.evaluate("uiCalls.some(call=>call.name==='apply_account_profile')"))
        page.get_by_role("button",name="Merge reviewed profile",exact=True).click()
        page.wait_for_function("!document.getElementById('profile-review-dialog').open && !localBusy")
        self.assertEqual(page.evaluate("uiCalls.find(call=>call.name==='apply_account_profile').args"),["profile-review-one"])


if __name__=="__main__":unittest.main()
